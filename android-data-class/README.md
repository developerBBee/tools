# android-data-class

通常の Kotlin の `class` のうち、**`data class` に移行したほうがよいもの**（値を持つことが主な役割のクラス）を検出し、ローカルで開ける**単一の HTML**（と CSV / JSON）に一覧化する静的解析ツールです。

- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は JS / CSS を埋め込んだ単一ファイルで、外部リソースを読み込みません
- 対象プロジェクトのファイルは読むだけで、書き換えません（`data` を付けるのは開発者が行います）

`data class` にすると、`equals()`・`hashCode()`・`toString()`・`copy()`・`componentN()` をコンパイラが作ります（[Data classes](https://kotlinlang.org/docs/data-classes.html)）。手で書いた `equals` などを消せて、プロパティを足したときの書き忘れもなくなります。
一方で、`==` の意味が「同じインスタンスか」から「プライマリコンストラクタのプロパティの値が同じか」に変わります（`==` は `equals()` を呼びます。[Equality](https://kotlinlang.org/docs/equality.html)）。そのため、このツールは「移行してよい」と言い切らず、区分を分けて示します。

## 使い方

```sh
python3 android-data-class/data_class.py /path/to/AndroidProject
open data-class.html   # macOS の場合
```

```sh
# CSV・JSON も出力
python3 android-data-class/data_class.py /path/to/AndroidProject --csv data-class.csv --json data-class.json

# 前回の JSON と比べる（解消した件数・新しく見つかった件数を表示）
python3 android-data-class/data_class.py /path/to/AndroidProject --json now.json --compare last.json

# 候補にしないクラスを足す（このアノテーションが付いたクラス・この型を継承するクラス）
python3 android-data-class/data_class.py /path/to/AndroidProject --exclude-annotation JsonAdapter --exclude-super BaseEntity

# 1 つのビルドバリアントに入るファイルだけを表示する
python3 android-data-class/data_class.py /path/to/AndroidProject --list-variants
python3 android-data-class/data_class.py /path/to/AndroidProject --variant freeDebug
```

`android-common/` と同じ階層に置いてください（ビルドバリアントの解析に `android-common/android_variants.py` を使います）。

| オプション | 説明 |
|---|---|
| `project` | Android プロジェクトのルートディレクトリ |
| `-o, --output` | 出力 HTML（既定: `data-class.html`） |
| `--csv PATH` | 検出結果を CSV（BOM 付き UTF-8）でも出力します |
| `--json PATH` | 検出結果を JSON でも出力します（`--compare` の入力に使えます） |
| `--compare JSON` | 前回の `--json` の出力と比べて、判定ごとの増減と、解消・新規の件数を表示します |
| `--include-tests` | テスト用のソースセット（`test`・`androidTest`・`testFixtures` で始まるもの）のクラスも検出します。既定は検出しません |
| `--exclude GLOB` | 除外するパス（ルートからの相対パスの glob）。複数指定できます |
| `--exclude-annotation NAME` | このアノテーションが付いたクラスを候補にしません。`@` と完全修飾名は省いても付けてもかまいません。複数指定できます |
| `--exclude-super NAME` | このクラス・interface を継承・実装するクラスを候補にしません。プロジェクトの中の継承（`A : B`、`B : NAME`）もたどります。複数指定できます |
| `--variant NAME` | このビルドバリアントに入るファイルのクラスだけを表示します。名前が違うと「エラー: 」で終了コード 2 |
| `--list-variants` | ビルドバリアントの一覧を表示して終了します |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q, --quiet` | 進捗とサマリーを表示しません |

## 判定

### 対象

Kotlin（`*.kt`）の通常の `class`（トップレベル・入れ子・関数の中のクラス）。**Java のクラスは検出しません**（Java には data class がないため。スーパークラスをたどるときだけ読みます）。

### 判定の区分

| 区分 | 条件 | 直し方 |
|---|---|---|
| `data class にできる` | プライマリコンストラクタの引数がすべて `val` で、関数（`equals`・`hashCode`・`toString` の上書きを除く）を持たず、下の「要確認」に当たらない | `class` の前に `data` を付ける |
| `コンストラクタへの移動が必要` | プロパティがクラスの本体にだけある（`class Foo { val a = "" }`）、またはコンストラクタの引数が `val` でない（`class Foo(a: String) { val a = a }`） | プロパティをプライマリコンストラクタの `val` に移してから `data` を付ける |
| `要確認` | 次のどれかに当たる。理由の欄に書きます | 理由を確かめて判断する |

「要確認」になる理由:

- **関数を持つ**（`fun load()`・`operator fun plus()` など）。処理を持つクラス（リポジトリ・サービスなど）を誤って勧めないためです。値のクラスに小さな関数があるだけなら、data class にしてかまいません
- **本体にも値を持つプロパティがある**（コンストラクタのプロパティに加えて `val created = System.currentTimeMillis()` など）。本体のプロパティは `equals`・`hashCode`・`toString`・`copy` に入りません（[Data classes: Properties declared in the class body](https://kotlinlang.org/docs/data-classes.html)）
- **スーパークラスを継承している**（`: Base(id)`）。生成される関数はそのクラスのコンストラクタのプロパティだけを使い、スーパークラスに `final` の `equals` などがあるとそれが使われます（[Data classes](https://kotlinlang.org/docs/data-classes.html)）
- **`copy`・`componentN` を自分で定義している**。data class では定義できません（同じページ）
- **コンストラクタが `private`**。作り方を制限している意図があるか確認します
- **配列（`Array<T>`・`IntArray` など）・`vararg`・関数型（`(Int) -> Unit`）のプロパティ**。生成される `equals` は、これらを中身ではなくインスタンスで比べます

### 印

| 印 | 意味 |
|---|---|
| `equals などを手書き` | `equals`・`hashCode`・`toString` を `override` で書いている。移行すると消せます（**強い候補**）。手書きのものを残すと、生成されたものではなく手書きのものが使われます。消す前に、今の比べ方が「コンストラクタの全プロパティで比べる」と同じか確かめます |
| `ライブラリの注意` | Gson（`@SerializedName`・`@Expose`）、Moshi（`@JsonClass`・`@Json`）、`@Parcelize`、Room（`@Entity`・`@ColumnInfo`・`@PrimaryKey`）、kotlinx.serialization（`@Serializable`）、`Parcelable` の手書きの実装。どれも data class で使えますが、理由の欄の注意を確かめます |

### 候補にしないクラス

件数はサマリーと HTML の「候補にしなかったクラス」に出します。

| 理由 | 例 |
|---|---|
| data class にできない・すでに別の種類 | `data`・`value` / `inline`・`enum`・`annotation`・`sealed`・`abstract`・`open`・`inner`・`expect` / `external` のクラス（`open` などが付けられないことは [Data classes](https://kotlinlang.org/docs/data-classes.html)。`inner` は外側のインスタンスへの参照を持つため外します） |
| `var` のプロパティがある | コンストラクタ・本体の `var`・`lateinit var`。値を変えると `hashCode` が変わり、`HashSet`・`HashMap` のキーとして使うと見つからなくなるため（利用者と相談して決めました） |
| プロパティがない | `class Empty`、関数だけのクラス |
| Realm のモデル | `RealmObject`・`RealmModel` などを継承・実装する、または `@RealmClass` |
| Android のクラス・例外などを継承 | 名前が `Activity`・`Fragment`・`View`・`Layout`・`Service`・`Receiver`・`Provider`・`Application`・`ViewModel`・`Adapter`・`ViewHolder`・`Exception`・`Error`・`Throwable`・`Dialog`・`Worker`・`Thread`・`Handler`・`LiveData`・`Callback` などで終わる型を、直接またはプロジェクトの中の基底クラス（Kotlin・Java）を通して継承する |
| DI のクラス | `@Inject constructor`、`@Singleton`・`@HiltViewModel`・`@Module` などのクラス |
| オプションで除外 | `--exclude-annotation`・`--exclude-super` |

### 除外のコメント

data class にしないと決めたクラスは、クラスの行にコメントを書くと一覧から外せます（除外した件数はサマリーに出します）。

```kotlin
class Token(val raw: String) // data-class:ignore

// data-class:ignore-next-line
class Handle(val id: Long)
```

## ビルドバリアント

- 各クラスに、そのファイルが入るバリアント（`paid のみ` など）を付けます。どのバリアントにも入らない場所（登録されていない `src/old` など）のクラスは「ビルド外」として件数に含めず、分けて示します
- **スーパークラスは、常にすべてのバリアントでたどります**。同じバリアントに入りうる定義をすべて調べ、どれかで Android のクラスなどに当たれば候補にしません。たとえば `FlavorBase` が free では Activity、paid では値のクラスなら、main の `class Screen(...) : FlavorBase()` は候補にしません。paid だけのクラスは、paid の `FlavorBase` だけをたどります
- `--variant` を指定すると、そのバリアントに入るファイルのクラスだけを出します。HTML でバリアントを選んだ結果は `--variant` の結果と同じです
- Gradle を読めないプロジェクト（`android { }` がない構成など）では、すべてのファイルを対象にします

## HTML の操作

- 上のカード: 判定ごとの件数。クリックで表示を切り替えます。`--compare` のときは前回との差も出します（場所の絞り込みをしていないとき）
- タブ: 一覧（判定・クラス・プロパティ・場所・コード）、ファイル別、モジュール別。見出しのクリックで並べ替えます
- 左の絞り込み: 検索（クラス名・プロパティ・パス・コード・宣言の場所）、印、モジュール、ソースセット、ビルドバリアント、ビルド外も表示
- 行をクリックすると、詳細（理由・直し方・除外のコメント）を右に表示します。「パスをコピー」で `path:line` をコピーします
- 「CSV」で、現在の絞り込みの結果を書き出します

## 出力

- CSV の列: `status, name, container, module, sourceSet, file, line, properties, flags, code, reasons, variants`（列を足すときは末尾に足します）
- JSON: `meta`（`tool`・件数 `counts`・印の件数 `flagCounts`・候補にしなかったクラスの件数 `skipped`・`variants` など）と `findings`（CSV と同じ項目と、入るバリアントの一覧 `in`。すべてなら `null`）
- `android-run-all` でまとめて実行し、`android-report` の改善項目（優先度「低」）に載ります

## 制限事項

- 正規表現と括弧の対応による軽量な解析です。型と import を解決しないため、スーパークラスは**単純名**でたどります。同じ単純名のクラスが別のパッケージにあると、両方をたどります（候補にしない側に倒れます）
- 「Android のクラスなどを継承」は名前の末尾で決めます。末尾が当たらないライブラリの基底クラス（独自の名前のもの）は「スーパークラスを継承している」の要確認になります。候補にしたくないものは `--exclude-super` で足してください
- **使われ方は見ません**。`===` での比較、`HashSet`・`HashMap` のキー、`IdentityHashMap`、同期のロックなど、インスタンスが同じかに頼るコードがあると、data class にすると動きが変わります。「data class にできる」も、移行前に使われ方を確かめてください
- ライブラリがリフレクションで作るクラス（Firestore の `toObject`、一部の JSON / XML のパーサーなど）は、アノテーションがないと見分けられません
- `val` の本体のプロパティが getter だけのもの（`val a get() = ...`）と委譲（`by lazy`）は値を持たないものとして扱い、`get()` の中の `field` は見ません
- Java のファイルは、スーパークラスをたどるために `class ... extends ... implements ...` を読むだけです。Java のクラスは検出しません
- ビルドバリアントの解析は `android-common` によります。`buildSrc`・`build-logic` の規約プラグインや `variantFilter`・`androidComponents { beforeVariants }` などで決めるバリアントは読めません

## ファイル構成

| ファイル | 内容 |
|---|---|
| `data_class.py` | 本体 |
| `template.html` | HTML のテンプレート（データを埋め込んで出力します） |
| `test_data_class.py` | テスト（`python3 -m unittest test_data_class`） |
| `testdata/sample/` | 判定のケースを集めたダミーのプロジェクト。クラスの行の `expect:` が期待する判定（テストのファイルは `expect-test:`）、`skip:` が候補にしない理由 |
| `testdata/variant-overlay/` | `android-common/testdata/variant-sample/` に重ねて、バリアントのケースを確かめるファイル |
| `testdata/variant-expected.json` | 重ねたプロジェクトの期待結果 |
