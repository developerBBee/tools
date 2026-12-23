# android-var-to-val

Kotlin の `var` のうち、**再代入されていないもの（`val` にできるもの）**を検出し、ローカルで開ける**単一の HTML**（と CSV / JSON）に一覧化する静的解析ツールです。

- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は JS / CSS を埋め込んだ単一ファイルで、外部リソースを読み込みません
- 対象プロジェクトのファイルは読むだけで、書き換えません（`var` を `val` に直すのは開発者が行います。結果のうち「val にできる」を書き換えるには [`android-refactor`](../android-refactor/) を使えます）

`val` にすると、値が変わらないことがコードから分かり、意図しない再代入をコンパイラが防ぎます。Kotlin の公式のコーディング規約も、ローカル変数・プロパティには、あとで変えるものでなければ `val` を使うよう勧めています（[Coding conventions: Immutability](https://kotlinlang.org/docs/coding-conventions.html#immutability)、[Properties](https://kotlinlang.org/docs/properties.html)）。

## 使い方

```sh
python3 android-var-to-val/var_to_val.py /path/to/AndroidProject
open var-to-val.html   # macOS の場合
```

```sh
# CSV・JSON も出力
python3 android-var-to-val/var_to_val.py /path/to/AndroidProject --csv var-to-val.csv --json var-to-val.json

# 前回の JSON と比べる（解消した件数・新しく見つかった件数を表示）
python3 android-var-to-val/var_to_val.py /path/to/AndroidProject --json now.json --compare last.json

# 1 つのビルドバリアントに入るファイルだけを表示する
python3 android-var-to-val/var_to_val.py /path/to/AndroidProject --list-variants
python3 android-var-to-val/var_to_val.py /path/to/AndroidProject --variant freeDebug
```

`android-common/` と同じ階層に置いてください（ビルドバリアントの解析に `android-common/android_variants.py` を使います）。

| オプション | 説明 |
|---|---|
| `project` | Android プロジェクトのルートディレクトリ |
| `-o, --output` | 出力 HTML（既定: `var-to-val.html`） |
| `--csv PATH` | 検出結果を CSV（BOM 付き UTF-8）でも出力します |
| `--json PATH` | 検出結果を JSON でも出力します（`--compare` の入力に使えます） |
| `--compare JSON` | 前回の `--json` の出力と比べて、判定ごとの増減と、解消・新規の件数を表示します |
| `--include-tests` | テスト用のソースセット（`test`・`androidTest`・`testFixtures` で始まるもの）の `var` も検出します。既定は検出しません。**テストからの代入は、指定しなくても再代入として数えます** |
| `--exclude GLOB` | 除外するパス（ルートからの相対パスの glob）。複数指定できます。除外したファイルの中の代入は探しません |
| `--ignore-reflection KIND` | リフレクションの可能性の手がかりのうち、使わないもの。`string`・`class`・`model`・`keep`・`all`（下の「リフレクションの可能性」）。複数指定できます。run-all からは `--args 'var-to-val=--ignore-reflection string'` で渡せます |
| `--variant NAME` | このビルドバリアントに入るファイルの検出だけを表示します。再代入の判定は、指定しても常にすべてのバリアントで行います |
| `--list-variants` | ビルドバリアントの一覧を表示して終了します |
| `--title TITLE` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q, --quiet` | 進捗とサマリーの表示を抑制します |

終了コードは、成功なら 0、引数の誤り（存在しないディレクトリ・バリアント名、別のツールの JSON を `--compare` に指定など）なら 2 です。メッセージは「エラー: 」で始まります。

## 判定

### 対象にする `var`

| 種類 | 例 | 再代入を探す範囲 |
|---|---|---|
| ローカル変数 | 関数・ラムダ・`init` の中の `var x = 0`、`var (a, b) = pair` | 宣言のあるブロックの、宣言より後 |
| プロパティ | クラス・`object`・`companion object` の中の `var x = 0` | `private`（または `private set`）ならそのファイル、それ以外はプロジェクト全体 |
| コンストラクタのプロパティ | `class A(var x: Int)` | 同上 |
| トップレベル | ファイルの直下の `var x = 0` | 同上 |

### 判定の区分

| 区分 | 意味 |
|---|---|
| `val にできる` | ローカル変数か `private` のプロパティ（`private set` を含む）で、再代入がない。宣言と代入を分けたローカル変数（`var x: Int` のあとに 1 回だけ `x = …`）も含みます |
| `公開・代入なし` | `private` でない（`public`・`internal`・`protected`）プロパティで、このプロジェクトの中に再代入がない。ほかのプロジェクト（このモジュールを使うアプリ・ライブラリ）やリフレクションからの代入は分からないので、`val にできる` と分けています |
| `要確認` | 再代入は見つからないが、ツールだけでは言い切れないもの。理由を一緒に表示します（下の表） |

`要確認` の理由:

| 理由 | 確かめること |
|---|---|
| アノテーション（`@Inject`・`@JvmField`・`@SerializedName`・`@Volatile`・`@Bindable` など） | DI・シリアライズ・データバインディングなどのライブラリが setter やフィールドで値を設定しないか。`@Suppress`・`@SuppressLint`・`@Deprecated`・`@VisibleForTesting` は対象外 |
| クラスのアノテーション（`@Keep`・`@Serializable`・`@JsonClass` など） | ライブラリがフィールドに値を設定しないか |
| リフレクションの可能性 | 下の「リフレクションの可能性」 |
| `open` | サブクラスで上書き・代入していないか |
| Realm のモデル（`RealmObject`・`RealmModel`・`@RealmClass`） | Realm は `var` のプロパティに値を設定します |
| Room の `@Entity` | コンストラクタにないプロパティは setter で設定されます |
| プロパティ参照（`::x`） | 参照先で値を設定していないか（`KMutableProperty` として渡しているなど） |
| 分岐ごとに代入している | `if` / `when` の分岐ごとに 1 回だけ代入しているなら `val` にできます。続けて 2 回代入しているもの、`try` と `catch` の両方で代入しているものは対象外です |
| `init` の中で 1 回だけ代入している | 初期化子のないプロパティ。`val` にして同じ場所で代入できます |

### リフレクションの可能性

リフレクションで使われるかもしれないものは、次の手がかりで見分けて `要確認` にします（[`android-refactor`](../android-refactor/) は `要確認` を書き換えません）。手がかりはすべてのバリアントから探し、クラスは単純名で結び付けます。判定は `android-common/android_reflection.py` にあります。

| 種類 | 手がかり |
|---|---|
| `string` | 宣言の名前と同じ文字列が Kotlin / Java のどこかにある（`getDeclaredField("x")`・`ObjectAnimator` の `"x"` → `setX`・`Class.forName("a.b.X")`）。`res/animator`・`res/xml` の `propertyName` / `attributeName` も。テストの中の文字列も数えます。コメント・アノテーションの引数・式の入った文字列・1 文字の文字列は除きます |
| `class` | `X::class`・`X.class` を渡しているクラスと、そのメンバー。`X::class.java.simpleName` のように名前を得るだけのもの、テストの中のもの、`Activity`・`Fragment`・`ViewModel` など（継承をたどる）は除きます |
| `model` | JSON などのモデル: `fromJson`・GsonXml の `fromXml` などに渡すクラス（`fromJson` などを包んだ独自の関数・クラスに渡すものも含む）、`TypeToken<…>` の中のクラス、Retrofit の戻り値と `@Body` などの型、`@SerializedName` などが 1 つでも付いたクラス。それらのプロパティの型と継承元もたどります。companion object の変数は、モデルの値に使われないので除きます |
| `keep` | ProGuard / R8 の `-keep` ルール（`*.pro` など）に名前かパッケージが書かれたクラス。`class * extends …` のように名前のないものは除きます |

- 同じ名前の文字列（JSON のキー・Intent の extra など）があるだけでも `要確認` になります。多すぎるときは `--ignore-reflection string` を指定してください
- 見つけられないもの: 実行時に組み立てる文字列、`toJson(obj)` にだけ渡すモデル、独自の関数（`parse<X>()` など）を通して渡すモデル、ライブラリの AAR に入っている keep ルール

### 再代入とみなすもの

- Kotlin: `x = …`、`x += …` など（`-=`・`*=`・`/=`・`%=`）、`x++`・`++x`・`x--`・`--x`。`this.x = …`・`this@Outer.x = …`・`obj.x = …`・`obj?.x = …`・`if (c) ++x`・`++list[0].x` も含みます
  - `import a.b.x as y` の `y` への代入は、`x` への代入としても数えます
  - 括弧の中の `x = …`（名前付き引数・既定値・アノテーションの引数）、`x == …`、`x[0] = …`（`set` の呼び出し）は再代入ではありません
  - `+=` は、`MutableList` などで `plusAssign` が呼ばれる場合も再代入とみなします（安全側）
  - 文字列テンプレートの中（`"${n++}"`）も探します。コメントと文字列の中身は除きます
- Java: `setX(…)` の呼び出し（`isX` という名前のプロパティは `setX(…)`）と、メソッド参照 `obj::setX`。`private` でないプロパティのとき
- レイアウト XML の双方向データバインディング `@={…}` の中にある名前。`private` でないプロパティのとき
- レイアウト XML の `app:x="@{…}"`（`android:`・`tools:` 以外の属性へのデータバインディング）。ビューの `setX` が呼ばれるため（[自動 setter](https://developer.android.com/topic/libraries/data-binding/binding-adapters#automatic-setters)）。`private` でないプロパティのとき

### 名前の結び付け

型を解決しないので、名前と場所で結び付けます。迷うときは「再代入あり」に倒し、`val` にすると壊れるものを出さないようにしています。

- ローカル変数: 修飾のない代入だけを数えます。内側のブロックで同じ名前の `var` を宣言している範囲の代入は、内側の変数のものとみなします
- プロパティ: 修飾のない代入は、同じ名前のローカル変数の範囲の中なら、そのローカル変数のものとみなします。同じ名前のプロパティを持つ別のクラスの中の代入（`x = …`・`this.x = …`）は、そのクラスのものとみなします。ただし、`apply`・`with`・`run`・DSL などのラムダ、拡張関数、継承しているかもしれない内側のクラス・`object` の中では、`this` が別のものを指すかもしれないので、決めつけずに両方に数えます（`let`・`forEach`・`launch` など、対象のプロパティを持つレシーバーに変わらない関数のラムダは除く）。それ以外の修飾のない代入（スコープ関数 `apply { x = 1 }`・継承したクラスの中など）と、`obj.x = …` はすべて数えます
- `private` のメンバーへの修飾のない代入は、宣言したクラスの中のものだけを数えます。`companion object` の `private`（`private set`）のメンバーは、外側のクラスの中の代入も数えます

### 対象外の `var`

`lateinit`、委譲（`by lazy`・`by Delegates.observable` など）、独自の `get()` / `set(value)`、`override`、`abstract`・`expect`・`actual`・`external`、`interface` のプロパティ、拡張プロパティ（`var Foo.bar`）。再代入があるものも出しません。
件数は HTML・JSON の `meta.skipped` に理由ごとに入ります。

### 除外のコメント

意図して `var` にしているものは、宣言の行にコメントを書くと除外できます。

```kotlin
var retryCount = 0 // var-to-val:ignore
// var-to-val:ignore-next-line
var cache = HashMap<String, Int>()
```

## ビルドバリアント

- ファイルごとに、どのソースセットにあり、どのビルドバリアント（フレーバー × ビルドタイプ）に入るかを `android-common` で求めます（[ビルド バリアントを設定する](https://developer.android.com/build/build-variants)）
- **再代入は、すべてのバリアントで探します**。宣言のあるファイルと代入のあるファイルが、同じバリアントに入りうるときだけ数えます
  - 例: `src/main` のプロパティを `src/free` のコードだけが代入していても、free では再代入があるので出しません
  - 例: `src/free` と `src/paid` に同じ名前のクラスがあるとき、free の代入は、同時に存在しない paid のクラスのプロパティには数えません
  - どのバリアントにも入らない場所（登録されていない `src/old` など）の代入は、ビルドに入るか分からないので、安全側に数えます
- `--variant` は表示の絞り込みです。判定は変わらないので、ほかのバリアントで再代入されるものを `val にできる` にしません
- 各検出に、そのファイルが入るバリアント（`free のみ` など）を付けます。どのバリアントにも入らない場所の宣言は「ビルド外」として分け、件数に含めません
- Gradle を読めないプロジェクト（`android { }` がない構成など）では、すべてのファイルを対象にします

## HTML の操作

- 上のカード: 判定ごとの件数。クリックで表示を切り替えます。`--compare` のときは前回との差も出します（場所の絞り込みをしていないとき）
- タブ: 一覧（判定・種類・名前・場所・コード）、ファイル別、モジュール別。見出しのクリックで並べ替えます
- 左の絞り込み: 検索（名前・パス・コード・宣言の場所）、種類、モジュール、ソースセット、ビルドバリアント（選んだ結果は `--variant` の結果と同じ）、ビルド外も表示
- 行をクリックすると、詳細（理由・代入を探した範囲・直し方）を右に表示します。「パスをコピー」で `path:line` をコピーします
- 「CSV」で、現在の絞り込みの結果を書き出します

## 出力

- CSV の列: `status, kind, name, visibility, module, sourceSet, file, line, container, code, reasons, variants`（列を足すときは末尾に足します）
- JSON: `meta`（`tool`・件数 `counts`・`kindCounts`・対象外の件数 `skipped`・`variants` など）と `findings`（CSV と同じ項目と、入るバリアントの一覧 `in`（すべてなら `null`）、`android-refactor` が書き換える位置の `column`（`var` の列、1 始まり）と `setter`（本体のない `private set` などの範囲 `[開始の行, 列, 終わりの行, 列]`。ないときは `null`））

## 制限事項

- 正規表現と括弧の対応による軽量な解析です。型・オーバーロード・import を解決しないため、名前で結び付けます（上の「名前の結び付け」）。同じ名前のプロパティが多いと、ほかのクラスへの代入で `val` にできるものを見落とすことがあります（見落としの側に倒しています）
- ほかのプロジェクト・モジュール外のコード・コード生成（kapt / KSP が作るコード）からの代入は分かりません。リフレクションは手がかりで見分けるので、見落とすことがあります。`fromJson` などのラッパーがライブラリの中にあるもの・`operator fun invoke` のものは、呼び出し元で渡しているクラスの、中のクラスまではたどれません。`公開・代入なし` と `要確認` は、確かめてから直してください
- 分岐ごとの代入は、`if` / `when` の分岐かどうかだけを見ます。どの経路でも 1 回だけ代入されるかは確かめないので `要確認` にします
- Java のファイルは setter の呼び出しを探すだけで、Java の変数・フィールドは検出しません。`build.gradle.kts` などのスクリプトも対象にしません
- ビルドバリアントの解析は `android-common` によります。`buildSrc`・`build-logic` の規約プラグインや `variantFilter`・`androidComponents { beforeVariants }` などで決めるバリアントは読めません

## ファイル構成

| ファイル | 内容 |
|---|---|
| `var_to_val.py` | 本体 |
| `template.html` | HTML のテンプレート（データを埋め込んで出力します） |
| `test_var_to_val.py` | テスト（`python3 -m unittest test_var_to_val`） |
| `testdata/sample/` | 判定のケースを集めたダミーのプロジェクト。各行の `expect:` が期待する判定（テストのファイルは `expect-test:`） |
| `testdata/variant-overlay/` | `android-common/testdata/variant-sample/` に重ねて、バリアントのケースを確かめるファイル |
| `testdata/variant-expected.json` | 重ねたプロジェクトの期待結果 |
