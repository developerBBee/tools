# android-gson-models

[Gson](https://github.com/google/gson) が読み書きする Kotlin / Java のクラスを、**使っている箇所からたどって**検出し、危険な箇所（NonNull なのに null が入る・既定値が使われない・難読化で名前が変わるなど）とともに、ローカルで開ける**単一の HTML**（と CSV / JSON）に一覧化する静的解析ツールです。Gson で XML を読む [GsonXml](https://github.com/stanfy/gson-xml) にも対応します。

- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は JS / CSS を埋め込んだ単一ファイルで、外部リソースを読み込みません
- 対象プロジェクトのファイルは読むだけで、書き換えません

Gson は、アノテーションがなくてもすべてのフィールドを読み書きします（[Gson User Guide](https://github.com/google/gson/blob/main/UserGuide.md)）。`@SerializedName` を探すだけでは対象のクラスが漏れるため、`fromJson` などに渡している型を起点に、フィールドの型・継承元までたどります。

## 使い方

```sh
python3 android-gson-models/gson_models.py /path/to/AndroidProject
open gson-models.html   # macOS の場合
```

```sh
# CSV・JSON も出力
python3 android-gson-models/gson_models.py /path/to/AndroidProject --csv gson-models.csv --json gson-models.json

# ソースにないラッパー（社内ライブラリなど）を指定する
python3 android-gson-models/gson_models.py /path/to/AndroidProject --gson-call XmlUtil.parse

# 前回の JSON と比べる
python3 android-gson-models/gson_models.py /path/to/AndroidProject --json now.json --compare last.json

# 1 つのビルドバリアントに入るファイルだけを表示する
python3 android-gson-models/gson_models.py /path/to/AndroidProject --variant freeDebug
```

`android-common/` と同じ階層に置いてください。

| オプション | 説明 |
|---|---|
| `project` | Android プロジェクトのルートディレクトリ |
| `-o, --output` | 出力 HTML（既定: `gson-models.html`） |
| `--csv PATH` | 検出結果を CSV（BOM 付き UTF-8）でも出力します |
| `--json PATH` | 検出結果を JSON でも出力します（`--compare` の入力に使えます） |
| `--compare JSON` | 前回の `--json` の出力と比べて、区分ごとの増減を表示します |
| `--gson-call [CLASS.]FUNCTION` | Gson の独自ラッパーの関数を指定します（下の「独自ラッパー」）。複数指定できます |
| `--retrofit-gson` | `GsonConverterFactory` が見つからなくても、Retrofit の API の型を対象にします |
| `--assume-minify` | `minifyEnabled true` が見つからなくても、「難読化で名前が変わる」を調べます（規約プラグインで有効にしているときなど） |
| `--include-tests` | テスト用のソースセットも対象にします。既定では、テストだけで使うクラスは出しません |
| `--exclude GLOB` | 除外するパス（ルートからの相対パスの glob）。複数指定できます |
| `--variant NAME` | このビルドバリアントに入るファイルのクラスだけを表示します。名前が違うと「エラー: 」で終了コード 2 |
| `--list-variants` | ビルドバリアントの一覧を表示して終了します |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q, --quiet` | 進捗とサマリーを表示しません |

## 検出のしかた

### 起点

| 使い方 | 対象にするもの |
|---|---|
| `fromJson`・`fromXml`（GsonXml）・`getAdapter` | `Foo::class.java`・`Foo.class`・`TypeToken<…>` の中のクラス。型引数・結果が入る変数の型も使います |
| `toJson`・`toJsonTree` | 渡している値の型。変数の宣言・初期値・関数の戻り値・`let` などをたどります |
| `TypeToken<…>`・`TypeToken.getParameterized` | 中に書いたクラス（Guava の `TypeToken` は除きます） |
| Retrofit の API | 戻り値（読み込み）と、`@Body`・`@Part`・`@PartMap`（書き出し）。`GsonConverterFactory` か `converter-gson` の依存があるときだけ（[Retrofit の converter](https://github.com/square/retrofit/tree/trunk/retrofit-converters/gson)）。Moshi などのコンバーターも使っているときは「要確認」。Retrofit 1 は既定で Gson とみなします |
| `registerTypeAdapter`・`context.deserialize` / `serialize` | 渡しているクラス |
| `@SerializedName`・`@Expose`・`@Since`・`@Until`・`@JsonAdapter` | 上のどこからもたどれなければ「アノテーションのみ」 |

起点のクラスから、フィールドの型（`List<Foo>` の中・`typealias` の先も）と継承元をたどります。`static`・`companion object`・`transient` / `@Transient`・getter だけのプロパティは、Gson が読み書きしないので除きます。

クラスは、import とパッケージまで見て決めます。同じ単純名のクラスが別のパッケージにあっても混同しません。

### 独自ラッパー

Gson の呼び出しを包んだ関数・クラスは**自動で見つけ**、呼び出し元の型をたどります。見つけたラッパーは HTML の「ラッパー・追えない呼び出し」のタブに出ます。

```kotlin
class XmlConverter(private val gsonXml: GsonXml) {                 // 名前は何でもかまわない
    fun <T> parse(xml: String, clazz: Class<T>): T = gsonXml.fromXml(xml, clazz)
}
converter.parse(xml, User::class.java)                             // User が対象になる
```

`Class<T>`・`KClass<T>`・`Type` の引数、`reified T`、`Any` の値を受け取る関数、ラッパーのラッパー、`class Store<T>(clazz: Class<T>)` のようなクラス、interface を通した呼び出しに対応します。

ラッパーの中身が対象プロジェクトのソースにないとき（AAR / JAR など）は、`--gson-call XmlUtil.parse` のように指定します。`parse` のように関数名だけでも指定できますが、同じ名前の無関係な関数も拾います。指定した名前に当たる呼び出しがなければ注意を出します。`android-run-all` では `--args "gson-models=--gson-call XmlUtil.parse"` と指定します。

### 区分

| 区分 | 条件 |
|---|---|
| `確実` | Gson を使っている箇所から、型をたどれた |
| `要確認` | 受け手が Gson か分からない呼び出し、実行時の型として使われうるサブクラス（interface・sealed class の実装、書き出しの open class の子）、カスタムアダプターで処理されるクラスのフィールドの型、ビルド外のコードだけが使うもの |
| `アノテーションのみ` | Gson のアノテーションはあるが、使っている箇所が見つからない。使っていないクラスか、ツールが追えない使い方 |

`確実` でも、すべてのクラスを見つけたという意味ではありません。**型を追えない呼び出し**の一覧を必ず確かめてください。

### 注意

| 注意 | 内容 |
|---|---|
| `項目がないと null` | 読み込むクラスの、NonNull の参照型のプロパティ。引数なしのコンストラクタがないと、Gson はコンストラクタを呼ばずに作るため、JSON に項目がないと null が入ります。`lateinit` は初期化されないまま残ります |
| `既定値が使われない` | 引数なしのコンストラクタがないクラスの、既定値・初期値のあるプロパティ。項目がないと null・0・false になります |
| `作れない・注意が要る型` | アダプターのない interface・抽象クラス・sealed class、`object`、内部クラス（`inner`・Java の static でない入れ子）、関数の中のクラス、関数型のプロパティ、`by lazy` などの委譲プロパティ |
| `難読化で名前が変わる` | `@SerializedName` も `@Keep` もなく、フィールドの名前を残す `-keep` ルールも見つからないもの。`minifyEnabled true` があるときだけ調べます（[Gson: R8 / ProGuard](https://github.com/google/gson/blob/main/Troubleshooting.md#proguard-r8)） |
| `JSON の null が入る` | 引数なしのコンストラクタがあるので項目がなければ既定値になるが、値が `null` だと NonNull でも null が入るもの（参考） |

Gson の README にも、Kotlin の non-null 型と既定値つきのコンストラクタには対応していないと書かれています（[Gson README](https://github.com/google/gson/blob/main/README.md)）。すべての引数に既定値を付けると、Kotlin が引数なしのコンストラクタを作ります（[Kotlin: Classes](https://kotlinlang.org/docs/classes.html)）。

上の動きは、Kotlin 2.0.21 と Gson 2.11.0・2.2.4、gson-xml-java 0.1.7 を JVM で動かして確かめました。`by lazy` のプロパティは、JSON に `名前$delegate` として出て、Gson 2.2.4 では書き出しが `StackOverflowError` になりました。関数の中のクラスは、2.2.4 では null、2.11.0 では普通のクラスとして扱われました。

カスタムアダプター（`registerTypeAdapter`・`@JsonAdapter`）があるクラスは、フィールドの注意を調べません。

### 除外のコメント

```kotlin
class Token(val raw: String) // gson-models:ignore

// gson-models:ignore-next-line
class Handle(val id: Long)
```

## ビルドバリアント

- 使っている箇所は、常にすべてのバリアントで探します。フィールドの型は、使っている側と同じバリアントに入るクラスだけをたどります（free のコードだけが読むクラスから、paid の同じ名前のクラスへは進みません）
- 各クラスに、そのファイルが入るバリアントを付けます。どのバリアントにも入らない場所のクラスは「ビルド外」として件数に含めず、分けて示します
- `--variant` は、そのバリアントに入るファイルのクラス・呼び出しだけを表示します。HTML でバリアントを選んだ結果と同じです

## HTML の操作

- 上のカード: 区分ごとの件数。クリックで表示を切り替えます
- タブ: 一覧、ファイル別、モジュール別、ラッパー・追えない呼び出し
- 左の絞り込み: 検索（クラス名・フィールド・パス・経路）、注意、向き（読み込み・書き出し）、モジュール、ソースセット、ビルドバリアント。「ラッパー・追えない呼び出し」には、検索と場所の絞り込みだけが効きます
- 行をクリックすると、**起点からたどった経路**・注意の説明・直し方を右に表示します

## 出力

- CSV の列: `status, name, fqn, kind, module, sourceSet, file, line, directions, customAdapter, flags, fields, risks, route, code, variants`（列を足すときは末尾に足します）
- JSON: `meta`、`findings`、`unresolved`（型を追えない呼び出し）、`wrappers`（見つけたラッパー）。`directions` の `r` は読み込み、`w` は書き出しです
- `android-report` の改善項目に、「確実」のクラスの注意を載せます

## 制限事項

- 正規表現と括弧の対応による軽量な解析です。コンパイラほど正確に型を解決しません
- 実行時に決まる型（`Class.forName`、`genericSuperclass` から取った型、`Any` の変数）は追えません。Gson の呼び出しと分かるものは「型を追えない呼び出し」に出ますが、受け手が Gson かも分からない呼び出しは出ません
- `operator fun invoke` を使ったラッパー（`converter(json, Foo::class.java)`）の呼び出し元はたどれません。`--gson-call` でも指定できません
- ソースにないクラス（ライブラリの中・生成されたコード）は対象にできません
- 受け手が Gson かは、宣言の型・初期値・名前（`gson` を含む）・import で決めます。名前や import だけで決めたものは誤ることがあります
- Java の `var`、Kotlin のラムダの引数は、よくある形（`let`・`forEach` など）だけに対応します
- `FieldNamingPolicy`・`ExclusionStrategy`・`excludeFieldsWithoutExposeAnnotation` などの設定は、Gson のインスタンスごとに区別しません
- Java のフィールドは、`@NonNull` が付いていても「項目がないと null」を出しません
- `enum` の定数の `@SerializedName` の有無は注意に出しません
- `-keep` ルールは、クラス名・`extends`・`@アノテーション` の指定と、フィールド全体を残す指定（`*;`・`<fields>;`）だけを読みます。フィールドを 1 つずつ書いたルールと `-if` は読みません
- `buildSrc`・`build-logic` の規約プラグインで決めるバリアント・難読化の設定は読めません

## ファイル構成

| ファイル | 内容 |
|---|---|
| `gson_models.py` | 本体（起点・ラッパーの追跡・区分・注意・出力） |
| `gson_source.py` | Kotlin / Java のソースの解析（クラス・関数・変数の宣言、名前の解決、式の型） |
| `template.html` | HTML のテンプレート |
| `test_gson_models.py` | テスト（`python3 -m unittest test_gson_models`） |
| `testdata/sample/` | 判定のケースを集めたダミーのプロジェクト。クラスの行の `expect:` が期待する結果。印のないクラスは検出しない |
| `testdata/variant-overlay/` | `android-common/testdata/variant-sample/` に重ねて、バリアントのケースを確かめるファイル |
| `testdata/variant-expected.json` | 重ねたプロジェクトの期待結果 |
