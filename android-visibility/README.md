# android-visibility

Kotlin の宣言のうち、**アクセス修飾子（可視性）を狭められるもの**（`private` にできるもの）を検出し、ローカルで開ける**単一の HTML**（と CSV / JSON）に一覧化する静的解析ツールです。

- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は JS / CSS を埋め込んだ単一ファイルで、外部リソースを読み込みません
- 対象プロジェクトのファイルは読むだけで、書き換えません（修飾子を直すのは開発者が行います。結果のうち「private にできる」を書き換えるには [`android-refactor`](../android-refactor/) を使えます）

Kotlin の宣言は、修飾子を書かなければ `public` になります。使う範囲より広く公開された宣言は、どこから使われているかを追いにくくし、変更の影響を広げます。宣言したクラス（トップレベルならファイル）の中でしか使わないものは `private` にできます（[Visibility modifiers](https://kotlinlang.org/docs/visibility-modifiers.html)）。

## 使い方

```sh
python3 android-visibility/visibility.py /path/to/AndroidProject
open visibility.html   # macOS の場合
```

```sh
# CSV・JSON も出力
python3 android-visibility/visibility.py /path/to/AndroidProject --csv visibility.csv --json visibility.json

# 前回の JSON と比べる（解消した件数・新しく見つかった件数を表示）
python3 android-visibility/visibility.py /path/to/AndroidProject --json now.json --compare last.json

# モジュールの中だけで使う public の宣言に「internal にできる」も出す（モジュールが 2 つ以上のとき）
python3 android-visibility/visibility.py /path/to/AndroidProject --suggest-internal

# 1 つのビルドバリアントに入るファイルだけを表示する
python3 android-visibility/visibility.py /path/to/AndroidProject --list-variants
python3 android-visibility/visibility.py /path/to/AndroidProject --variant freeDebug
```

`android-common/` と同じ階層に置いてください（ビルドバリアントの解析に `android-common/android_variants.py` を使います）。

| オプション | 説明 |
|---|---|
| `project` | Android プロジェクトのルートディレクトリ |
| `-o, --output` | 出力 HTML（既定: `visibility.html`） |
| `--csv PATH` | 検出結果を CSV（BOM 付き UTF-8）でも出力します |
| `--json PATH` | 検出結果を JSON でも出力します（`--compare` の入力に使えます） |
| `--compare JSON` | 前回の `--json` の出力と比べて、判定ごとの増減と、解消・新規の件数を表示します |
| `--include-tests` | テスト用のソースセット（`test`・`androidTest`・`testFixtures` で始まるもの）の宣言も検出します。既定は検出しません。**テストからの参照は、指定しなくても数えます** |
| `--suggest-internal` | モジュールの中だけで参照されている `public` の宣言に「internal にできる」を出します。モジュールが 1 つのときは出しません（注意を表示します） |
| `--exclude GLOB` | 除外するパス（ルートからの相対パスの glob）。複数指定できます。除外したファイルの中の参照は探しません |
| `--ignore-reflection KIND` | リフレクションの可能性の手がかりのうち、使わないもの。`string`・`class`・`model`・`keep`・`all`（下の「リフレクションの可能性」）。複数指定できます。run-all からは `--args 'visibility=--ignore-reflection string'` で渡せます |
| `--variant NAME` | このビルドバリアントに入るファイルの検出だけを表示します。参照は、指定しても常にすべてのバリアントで探します |
| `--list-variants` | ビルドバリアントの一覧を表示して終了します |
| `--title TITLE` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q, --quiet` | 進捗とサマリーの表示を抑制します |

終了コードは、成功なら 0、引数の誤り（存在しないディレクトリ・バリアント名、別のツールの JSON を `--compare` に指定など）なら 2 です。メッセージは「エラー: 」で始まります。

## 判定

### 対象にする宣言

`private` でない（`public`・`internal`・`protected` の）Kotlin の宣言です。Java・XML の宣言は検出しません（参照元としてだけ数えます）。

| 種類 | 例 | `private` にしたときに見える範囲 |
|---|---|---|
| クラス | トップレベルの `class`・`object`・`interface`・`enum class` | そのファイル |
| 入れ子のクラス | クラスの中の `class`・`inner class`・`object` | 外側のクラス |
| 関数 | クラス・`object`・トップレベルの `fun`（拡張関数を含む） | クラス（トップレベルならファイル） |
| プロパティ | クラス・トップレベルの `val` / `var`、コンストラクタの `val` / `var` | 同上 |
| 定数（const） | `const val` | 同上 |
| typealias | トップレベルの `typealias` | そのファイル |

見える範囲は Kotlin の規則に合わせています（[Visibility modifiers](https://kotlinlang.org/docs/visibility-modifiers.html)、[Companion objects](https://kotlinlang.org/docs/object-declarations.html#companion-objects)）。

- クラスのメンバーの `private` は「そのクラスの中（そのメンバーを含む）」で見えます。入れ子のクラスの中からの参照は、外側のクラスの中とみなします
- 外側のクラスからは、入れ子のクラス（コンパニオンオブジェクトを除く）の `private` のメンバーは見えません。入れ子のクラスのメンバーは、その入れ子のクラスの中だけを範囲にします
- **コンパニオンオブジェクトのメンバー**は、外側のクラスから `private` のものも使えるので、外側のクラスの中を範囲にします
- `protected` のメンバーが、宣言したクラスの中だけで使われていれば（サブクラスから使われていなければ）`private` にできます

### 判定の区分

| 区分 | 意味 | 提案 |
|---|---|---|
| `private にできる` | 宣言したクラス（トップレベルならファイル）の中だけで参照されている | `private` |
| `テストからのみ参照` | クラス・ファイルの外からの参照が、テスト用のソースセットからだけ | `private`（テストを公開の API 経由に書き直す）か `@VisibleForTesting` を付ける |
| `参照が見つからない` | どこからも参照されていない。未使用の可能性があります（リフレクションなどは分からないので言い切りません） | 削除するか `private` |
| `internal にできる` | `--suggest-internal` のときだけ。同じモジュールの中だけで参照されている `public` の宣言 | `internal` |
| `要確認` | 上のどれかに当たるが、ツールだけでは言い切れないもの。理由を一緒に表示します（下の表） | 理由を確かめる |

- `@VisibleForTesting` が付いていて、外からの参照がテストだけのものは、テストのために公開していると分かるので出しません
- `internal` は、同じモジュールの test のソースセットからも使えます（[Modules](https://kotlinlang.org/docs/visibility-modifiers.html#modules)）。そのため、テストからの参照があっても、同じモジュールの中なら `internal にできる` にします
- モジュールが 2 つ以上あり `--suggest-internal` を指定しないときは、`internal にできる` に当たる宣言の件数だけをサマリーに出します

`要確認` の理由:

| 理由 | 確かめること |
|---|---|
| アノテーション（`@Inject`・`@JvmStatic`・`@JvmField`・`@JvmName`・`@SerializedName`・`@BindingAdapter`・`@Serializable` など） | DI・シリアライズ・データバインディング・Java からの呼び出しなどで、ライブラリやほかのコードが使わないか。`@Suppress`・`@Deprecated`・`@Composable`・`@Preview`・`@OptIn`・`@RequiresApi` などは対象外 |
| `open` | サブクラス（ほかのプロジェクトを含む）が上書き・利用していないか。`override` の宣言は、同じ名前のものを参照として数えます |
| data class のコンストラクタのプロパティ | 分解宣言 `val (a, b) = …` は名前を使わずに参照するので、ツールでは見つけられません |
| クラスのアノテーション（`@Serializable`・`@Parcelize`・`@Entity`・`@JsonClass`・`@Keep` など）、Realm のモデル | ライブラリがプロパティをリフレクションで使わないか |
| リフレクションの可能性 | 下の「リフレクションの可能性」 |
| Android のフレームワークがインスタンスを作るクラス（`Activity`・`Fragment`・`Service`・`BroadcastReceiver`・`ContentProvider`・`Application`・`Worker`・`ViewModel`・`View` などを継承。プロジェクトの中の基底クラスもたどります） | フレームワークがクラス名からインスタンスを作るので、`private` にはしません（`internal` は可） |
| 広い宣言のシグネチャで使われている | `private` にするクラス・typealias が、それより広い宣言の型・引数・戻り値・継承に出てくると、コンパイルエラーになります。その宣言も一緒に狭めるか、そのままにします |
| 公開の inline 関数の本体で使われている | public / protected の inline 関数の本体は、`private`・`internal` の宣言を使えません（[Restrictions for public API inline functions](https://kotlinlang.org/docs/inline-functions.html#restrictions-for-public-api-inline-functions)） |

### リフレクションの可能性

リフレクションで使われるかもしれないものは、次の手がかりで見分けて `要確認` にします（[`android-refactor`](../android-refactor/) は `要確認` を書き換えません）。手がかりはすべてのバリアントから探し、クラスは単純名で結び付けます。判定は `android-common/android_reflection.py` にあります。

| 種類 | 手がかり |
|---|---|
| `string` | 宣言の名前と同じ文字列が Kotlin / Java のどこかにある（`getDeclaredField("x")`・`ObjectAnimator` の `"x"` → `setX`・`Class.forName("a.b.X")`）。`res/animator`・`res/xml` の `propertyName` / `attributeName` も。テストの中の文字列も数えます。コメント・アノテーションの引数・式の入った文字列・1 文字の文字列は除きます |
| `class` | `X::class`・`X.class` を渡しているクラスと、そのメンバー。`X::class.java.simpleName` のように名前を得るだけのもの、テストの中のもの、`Activity`・`Fragment`・`ViewModel` など（継承をたどる）は除きます |
| `model` | JSON などのモデル: `fromJson`・GsonXml の `fromXml` などに渡すクラス（`fromJson` などを包んだ独自の関数・クラスに渡すものも含む）、`TypeToken<…>` の中のクラス、Retrofit の戻り値と `@Body` などの型、`@SerializedName` などが 1 つでも付いたクラス。それらのプロパティの型と継承元もたどります。モデルの関数は対象にしません |
| `keep` | ProGuard / R8 の `-keep` ルール（`*.pro` など）に名前かパッケージが書かれたクラス。`class * extends …` のように名前のないものは除きます |

- `参照が見つからない`・`テストからのみ参照` のものは、区分を変えずに理由だけを付けます（どちらも `android-refactor` は書き換えません）
- 同じ名前の文字列（JSON のキー・Intent の extra など）があるだけでも `要確認` になります。多すぎるときは `--ignore-reflection string` を指定してください
- 見つけられないもの: 実行時に組み立てる文字列、`toJson(obj)` にだけ渡すモデル、独自の関数（`parse<X>()` など）を通して渡すモデル、ライブラリの AAR に入っている keep ルール

### 参照とみなすもの

- Kotlin: 宣言の名前の出現（呼び出し・参照・`::name`・型の注釈・継承・`import`・アノテーション `@Name`・文字列テンプレート `"$name"`・`"${name}"`）
  - 宣言そのもの、引数・プロパティの宣言（`name: Type`）、名前付き引数（`f(name = 1)`）は数えません
  - 関数・クラスの自分の本体の中の参照（再帰・自分のクラス名）は数えません。自分の中だけで使うものは `参照が見つからない` になります
  - コメントと文字列の中身は除きます
- Java: 名前の出現。プロパティは getter / setter の名前（`getName`・`setName`、`isOpen` は `isOpen`・`setOpen`）も探します
- XML（`res/` の下と `AndroidManifest.xml`）: 要素名（独自のビュー `<com.example.MyView>`）、属性の値（`android:name=".MainActivity"`・`android:onClick="onSave"`・`tools:context`・データバインディングの式 `@{vm.title}`）、データバインディングの式を持つ独自の属性の名前（`app:badgeText="@{…}"` は `setBadgeText` を呼ぶ）。リソースの参照（`@string/…`・`@+id/…`）は除きます。XML からの参照は、本番のコードからの参照として扱います（[`<activity>` の android:name](https://developer.android.com/guide/topics/manifest/activity-element#nm)）

### 名前の結び付け

型を解決しないので、名前・場所・パッケージで結び付けます。迷うときは「参照あり」に倒し、`private` にするとコンパイルできなくなるものを出さないようにしています。

- トップレベルの宣言: 別のパッケージのファイルからの参照は、そのファイルが `import パッケージ.名前`（または `パッケージ.*`）しているか、完全修飾名で書いたときだけ数えます
- 修飾のない参照: ローカル変数・引数（関数・ラムダ・`for`・`catch`）の範囲の中なら、そのローカルのものとみなします。同じ名前のメンバーを持つ別のクラスの中なら、そのクラスのものとみなします
- `Other.name`: `Other` が同じ名前のメンバーを持つ別のクラスなら、そのクラスのものとみなします（コンパニオンの `TAG` など）。それ以外の `obj.name` はすべて数えます
- ビルドバリアント: 宣言のファイルと参照のファイルが同じバリアントに入りうるときだけ数えます（下の「ビルドバリアント」）

### 対象外の宣言

すでに `private` のもの、`private` のクラスの中のもの、関数の中の宣言（ローカル変数・ローカル関数）、ローカル・匿名のクラス（`object : …`）のメンバー、`override`、`abstract`・`expect`・`actual`・`external`、`interface` のメンバー、`operator` の関数（記号で呼ばれるため参照を探せない）、トップレベルの `main` 関数、コンパニオンオブジェクトそのもの、テストランナーが使うもの（`@Test`・`@Before`・`@Rule` などが付いた宣言と、それを持つクラス）、コンストラクタ。
クラス・ファイルの外から参照があるもの（狭められないもの）も出しません。件数は HTML・JSON の `meta.skipped` に理由ごとに入ります。

### 除外のコメント

意図して公開しているものは、宣言の行にコメントを書くと除外できます。

```kotlin
val retryCount = 0 // visibility:ignore
// visibility:ignore-next-line
fun publicForPlugins() = Unit
```

## ビルドバリアント

- ファイルごとに、どのソースセットにあり、どのビルドバリアント（フレーバー × ビルドタイプ）に入るかを `android-common` で求めます（[ビルド バリアントを設定する](https://developer.android.com/build/build-variants)）
- **参照は、すべてのバリアントで探します**。宣言のあるファイルと参照のあるファイルが、同じバリアントに入りうるときだけ数えます
  - 例: `src/main` のクラスのメンバーを `src/free` のコードだけが使っていても、free では外から参照があるので出しません
  - 例: `src/free` と `src/paid` に同じ名前のクラスがあるとき、free のコードからの参照は、同時に存在しない paid のクラスには数えません。paid のクラスの中だけで使うメンバーは `private にできる` になります
  - 例: `testPaid` のテストからの参照は、free のバリアントにしか入らないクラスには数えません
  - どのバリアントにも入らない場所（登録されていない `src/old` など）からの参照は、ビルドに入るか分からないので、安全側に数えます
- `--variant` は表示の絞り込みです。判定は変わらないので、ほかのバリアントで使われるものを `private にできる` にしません
- 各検出に、そのファイルが入るバリアント（`free のみ` など）を付けます。どのバリアントにも入らない場所の宣言は「ビルド外」として分け、件数に含めません
- Gradle を読めないプロジェクト（`android { }` がない構成など）では、すべてのファイルを対象にします

## HTML の操作

- 上のカード: 判定ごとの件数。クリックで表示を切り替えます。`--compare` のときは前回との差も出します（場所の絞り込みをしていないとき）
- タブ: 一覧（判定と提案・種類・名前・場所・参照の数・コード）、ファイル別、モジュール別。見出しのクリックで並べ替えます
- 左の絞り込み: 検索（名前・パス・コード・宣言の場所）、種類、今の可視性、モジュール、ソースセット、ビルドバリアント（選んだ結果は `--variant` の結果と同じ）、ビルド外も表示
- 行をクリックすると、詳細（理由・クラス・ファイルの外からの参照の場所・直し方）を右に表示します。「パスをコピー」で `path:line` をコピーします
- 「CSV」で、現在の絞り込みの結果を書き出します

## 出力

- CSV の列: `status, kind, name, visibility, suggest, module, sourceSet, file, line, container, code, reasons, insideRefs, testRefs, outsideRefs, refSamples, variants`（列を足すときは末尾に足します）
  - `visibility` は今の可視性（書いていなければ `public`）、`suggest` は提案する可視性
  - `insideRefs` はクラス・ファイルの中の参照の数、`testRefs`・`outsideRefs` は外からの参照（テスト・本番）の数、`refSamples` は外からの参照の場所（最大 8 か所）
- JSON: `meta`（`tool`・件数 `counts`・`kindCounts`・対象外の件数 `skipped`・`variants`・`suggestInternal`・`multiModule` など）と `findings`（CSV と同じ項目と、入るバリアントの一覧 `in`（すべてなら `null`）、`android-refactor` が書き換える位置の `column`（宣言の名前の列、1 始まり））

## 制限事項

- 正規表現と括弧の対応による軽量な解析です。型・オーバーロード・継承を解決しないため、名前で結び付けます（上の「名前の結び付け」）。同じ名前の宣言が多いと、ほかのクラスへの参照を数えてしまい、狭められるものを見落とすことがあります（見落としの側に倒しています）
- スコープ関数（`with(obj) { name }`・`obj.apply { name }`）の中の修飾のない参照は、それを囲むクラスが同じ名前のメンバーを持つと、そのクラスのものとみなします。Kotlin では受け取り手（`obj`）のメンバーが優先されるので、まれに `private にできる` と誤ることがあります
- ほかのプロジェクト（このモジュールを使うアプリ・ライブラリ）・コード生成（kapt / KSP・データバインディング・Hilt が作るコード）からの参照は分かりません。リフレクションは手がかりで見分けるので、見落とすことがあります。`fromJson` などのラッパーがライブラリの中にあるもの・`operator fun invoke` のものは、呼び出し元で渡しているクラスの、中のクラスまではたどれません。ライブラリとして配布しているモジュールの宣言は、確かめてから直してください
- 分解宣言（`component1()` など）・演算子・`by` の委譲（`getValue`）のように、名前を書かずに呼ばれるものは参照として見つけられません。`operator` の関数は対象外、data class のコンストラクタのプロパティは `要確認` にしています
- 「広い宣言のシグネチャで使われている」は、同じファイル（`internal` の提案では参照のあるファイル）の宣言だけを見ます。ほかのファイルの宣言のシグネチャで使われているときは、外からの参照になるので出しません
- Java のファイルは名前の出現を探すだけで、Java の宣言は検出しません。`@JvmName` で Java の名前を変えたものは `要確認` にしています
- ビルドバリアントの解析は `android-common` によります。`buildSrc`・`build-logic` の規約プラグインや `variantFilter`・`androidComponents { beforeVariants }` などで決めるバリアントは読めません

## ファイル構成

| ファイル | 内容 |
|---|---|
| `visibility.py` | 本体 |
| `template.html` | HTML のテンプレート（データを埋め込んで出力します） |
| `test_visibility.py` | テスト（`python3 -m unittest test_visibility`） |
| `testdata/sample/` | 判定のケースを集めたダミーのプロジェクト（`app` と `core` の 2 モジュール）。各行の `expect:` が期待する判定（`expect-internal:` は `--suggest-internal` のとき、`expect-test:` はテストの宣言） |
| `testdata/variant-overlay/` | `android-common/testdata/variant-sample/` に重ねて、バリアントのケースを確かめるファイル |
| `testdata/variant-expected.json` | 重ねたプロジェクトの期待結果 |
