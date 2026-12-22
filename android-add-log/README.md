# android-add-log

Kotlin / Java の関数（メソッド）の先頭に、**関数が呼ばれたことを示す Timber の verbose ログ**を足すツールです。

```kotlin
override fun onCreate(savedInstanceState: Bundle?) {
    if (Timber.treeCount > 0) Timber.v("[add-log] MainActivity.onCreate (MainActivity.kt:14) <- %s", Throwable().stackTrace.getOrNull(1)?.let { addLogFrame -> addLogFrame.className.substringAfterLast('.') + "." + addLogFrame.methodName + " (" + addLogFrame.fileName + ":" + addLogFrame.lineNumber + ")" }) // android-add-log
    super.onCreate(savedInstanceState)
```

```java
public void run() {
    if (Timber.treeCount() > 0) { StackTraceElement[] addLogStack = new Throwable().getStackTrace(); StackTraceElement addLogFrame = addLogStack.length > 1 ? addLogStack[1] : null; Timber.v("[add-log] LegacyHelper.run (LegacyHelper.java:34) <- %s", addLogFrame == null ? null : addLogFrame.getClassName().substring(addLogFrame.getClassName().lastIndexOf('.') + 1) + "." + addLogFrame.getMethodName() + " (" + addLogFrame.getFileName() + ":" + addLogFrame.getLineNumber() + ")"); } // android-add-log
    System.out.println("run");
```

Logcat には、たとえば次のように出ます（例のクラス名・行番号は架空です。`<-` の後ろが呼び出し元。`(ファイル名:行番号)` はどちらもクリックでその行を開くリンクになります）。

```
V/MainActivity: [add-log] MainActivity.onCreate (MainActivity.kt:14) <- Activity.performCreate (Activity.java:8595)
V/LoginViewModel: [add-log] LoginViewModel.login (LoginViewModel.kt:31) <- LoginFragment.onLoginClicked (LoginFragment.kt:58)
```

`--no-caller` を付けると、呼び出し元を付けない短い形（`Timber.v("[add-log] MainActivity.onCreate (MainActivity.kt:14)")`）になります。

- **既定では書き込みません**（dry-run）。差分（`add-log.patch`）と HTML のプレビュー（`add-log.html`）を出します。`--apply` を指定したときだけ、対象のファイルに書き込みます
- メッセージの先頭に接頭辞（既定は `[add-log] `）を付けます。Logcat でこの文字列を検索すると、このツールで足したログだけに絞り込めます（`--prefix` で変えられます）
- 足した行には目印（`// android-add-log`）を付けます。`--remove` で、目印の付いた行だけを消せます。もう一度実行しても二重には足しません
- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は JS / CSS を埋め込んだ単一ファイルで、外部リソースを読み込みません。AI は使いません

`Timber.v` は Verbose の優先度でログを出します（[Timber](https://github.com/JakeWharton/timber)、[Log.v](https://developer.android.com/reference/android/util/Log#v(java.lang.String,%20java.lang.String))）。ログが出るのは、アプリが `Timber.plant(...)` で Tree を植えたときだけです。ふつうはデバッグビルドだけで `Timber.plant(Timber.DebugTree())` を呼びます（DebugTree はクラス名をタグにします）。

## 使い方

```sh
# 1. 差分とプレビューを作る（書き込まない）
python3 android-add-log/add_log.py /path/to/AndroidProject
open add-log.html   # macOS の場合

# 2a. すべてを書き込む（確認を省くときは -y）
python3 android-add-log/add_log.py /path/to/AndroidProject --apply

# 2b. HTML のチェックボックスで選んで「選択を保存」した JSON の分だけ書き込む
python3 android-add-log/add_log.py /path/to/AndroidProject --select ~/Downloads/add-log-selection.json --apply

# 2c. 差分を git で当てる（対象のプロジェクトのルートで）
cd /path/to/AndroidProject && git apply /path/to/add-log.patch

# 3. 調べ終わったら、足したログを消す
python3 android-add-log/add_log.py /path/to/AndroidProject --remove --apply
```

```sh
# 場所・言語・バリアントを絞る
python3 android-add-log/add_log.py /path/to/AndroidProject --include 'app/src/main/java/com/example/login/*'
python3 android-add-log/add_log.py /path/to/AndroidProject --lang kotlin --variant freeDebug

# 既定で対象外の関数にも足す
python3 android-add-log/add_log.py /path/to/AndroidProject --include-constructors --include-composable
```

書き込んだあとは、ビルドして確かめてください。**Timber を依存に宣言しているモジュールのファイルだけ**を書き換えます（下の「対象にするモジュール」）。

| オプション | 説明 |
|---|---|
| `project` | 対象の Android プロジェクトのルート |
| `--remove` | このツールで足したログ（目印 `// android-add-log` の付いた `Timber.v(...)` の行と `import timber.log.Timber` の行）を消します |
| `--lang LANG` | 対象の言語（`kotlin` / `java`）。複数指定できます。既定は両方 |
| `--include GLOB` | このパス（ルートからの相対パスの glob）のファイルだけを対象にします。複数指定できます |
| `--exclude GLOB` | 対象から外すパス（ルートからの相対パスの glob）。複数指定できます |
| `--variant NAME` | このビルドバリアント（例: `freeDebug`）に入るファイルだけを対象にします |
| `--list-variants` | ビルドバリアントの一覧を表示して終了します |
| `--include-tests` | テスト（`test` / `androidTest` / `testFixtures`）のファイルも対象にします |
| `--include-constructors` | コンストラクタにも足します（Kotlin の `init` ブロック・セカンダリコンストラクタ、Java のコンストラクタ） |
| `--include-composable` | `@Composable` の関数にも足します |
| `--include-object-methods` | `toString` / `equals` / `hashCode` にも足します |
| `--exclude-private` | `private` の関数には足しません |
| `--no-caller` | 呼び出し元（スタックトレースの 1 つ上のフレーム）をメッセージに付けません。足す行が短くなり、スタックトレースを取る処理もなくなります |
| `--prefix TEXT` | メッセージの先頭に付ける文字列（既定: `[add-log] `）。`--prefix ""` で付けません。改行・制御文字は使えません |
| `--select JSON` | HTML の「選択を保存」で保存した JSON。選んだ変更だけを当てます |
| `-o, --output` | 出力 HTML（既定: `add-log.html`） |
| `--patch PATH` | 出力する差分（既定: `add-log.patch`） |
| `--csv PATH` | 変更の一覧を CSV（BOM 付き UTF-8）でも出力します |
| `--json PATH` | 変更の一覧を JSON でも出力します |
| `--apply` | 選んだ変更を対象のファイルに書き込みます（既定は書き込みません） |
| `-y, --yes` | `--apply` の確認を省きます。端末から実行していないとき（パイプ・CI など）は、`-y` がないと書き込みません |
| `-q, --quiet` | サマリーの表示を抑制します |

終了コードは、成功なら 0、引数の誤り（存在しないディレクトリ・バリアント、別のツールの選択の JSON、`--apply` で確認できないなど）なら 2 です。メッセージは「エラー: 」で始まります。

## 足す規則

### メッセージ

`"[add-log] クラス名.関数名 (ファイル名.kt:行番号)"`（接頭辞 + クラス名.関数名 + 末尾のリンク）です。引数の値は出しません（個人情報などがログに出ないように）。

- **接頭辞**: このツールで足したログだけを Logcat で絞り込むための文字列です。Android Studio の Logcat の検索欄に `message:[add-log]` と入れると絞り込めます（`message:` はメッセージに含まれるかで絞り込むキー）（[Logcat のクエリ](https://developer.android.com/studio/debug/logcat#key-value-search)）。`adb logcat` なら `| grep "\[add-log\]"` です
- **タグ**: 付けません。Timber の DebugTree が、呼び出したクラス名を自動でタグにします（[Timber](https://github.com/JakeWharton/timber)）。クラス名のタグでの絞り込みはそのまま使えます
- 接頭辞の `"`・`\`（と Kotlin の `$`）はエスケープします

- **末尾のリンク** `(MainActivity.kt:14)`: 拡張子付きのファイル名と、足したログ（`Timber.v(...)`）の行番号です。行番号は、同じファイルに選んだ変更（ほかの関数へのログ・式本体の書き換え・import）をすべて当てた後の行です。Android Studio の Logcat は、メッセージの中の `ファイル名.kt:行番号` / `ファイル名.java:行番号` をリンクにし、クリックするとその行を開きます。プロジェクトに同じ名前のファイルが複数あるとき（フレーバーごとの同名ファイルなど）は、どれを開くかを選ぶリンクになります（Android Studio の [`SimpleFileLinkFilter`](https://github.com/JetBrains/android/blob/master/logcat/src/com/android/tools/idea/logcat/hyperlinks/SimpleFileLinkFilter.kt)。公式ドキュメントには書かれていない動きです）
- ファイル名が英字・`_` 以外で始まるもの、英数字・`.`・`_`・`-` 以外の文字を含むものは、リンクになりません

- **呼び出し元** ` <- A.foo (A.kt:55)`（既定。`--no-caller` で付けません）: その関数を呼んだ関数です。実行時にスタックトレース（[`Throwable.getStackTrace`](https://developer.android.com/reference/java/lang/Throwable#getStackTrace())）を取り、1 つ上のフレーム（[`StackTraceElement`](https://developer.android.com/reference/java/lang/StackTraceElement)）を、メッセージの前半と同じ形の「クラス名.関数名 (ファイル名:行番号)」で出します。クラス名はパッケージを除いた名前です（`getClassName()` の最後の `.` より後ろ。入れ子のクラスは `Outer$Inner`、Kotlin のトップレベル関数は `UtilsKt`、ラムダ・無名クラスの中からの呼び出しは `Screen$show$1` / `Screen$onCreate$lambda$0` のような、コンパイラが付けた JVM のクラス名になります）。パッケージが違う同じ名前のクラスは見分けられませんが、`(A.kt:55)` は Logcat のリンクになり、呼び出した行を開けます。ファイル名・行番号が分からないフレームは `null` / `-1` などになります
  - スタックトレースを取るのは重い処理なので、`Timber.treeCount`（植えた Tree の数）が 0 のとき（リリースビルドで Tree を植えていないときなど）は取りません。Kotlin からの書き方は Timber のバージョンで違うため（Timber 5 はプロパティの `Timber.treeCount`、Timber 4 は関数の `Timber.treeCount()`）、そのモジュールの build.gradle(.kts) かバージョンカタログに書いたバージョンで選びます。読めないときは Timber 5 の書き方にして、注意を出します。Java はどちらも `Timber.treeCount()` です
  - 書式（`%s`）を使うので、Timber はメッセージを `String.format` で整形します。接頭辞の `%` は `%%` にして足します
  - Kotlin の `inline` 関数は、呼び出し元に展開されるので、自分のフレームがスタックに積まれません（[インライン関数](https://kotlinlang.org/docs/inline-functions.html)）。そのため 1 つ上ではなく 0 番目のフレーム（展開された先 = 本当の呼び出し元）を、`<- Screen.show (inline)` のように「クラス名.関数名」だけで出します。このフレームの行番号は、Kotlin が展開したコードに付ける番号（ファイルの行数より大きい番号）で、Logcat のリンクが正しい行を開かないため出しません
  - Java では、スタックトレースとフレームをローカル変数 `addLogStack` / `addLogFrame` に入れます（同じ名前の変数がある関数では、コンパイルできません）。Kotlin では、フレームをラムダの引数 `addLogFrame` で受けます。フレームが足りないとき（スレッドの入口など）は `null` を出します

下の表の例は、接頭辞と末尾のリンク・呼び出し元を除いた部分です。

| 場所 | メッセージの例 |
|---|---|
| クラスのメソッド | `MainActivity.onCreate`（実際のメッセージは `[add-log] MainActivity.onCreate`） |
| 入れ子のクラス（`inner` を含む）・Java の入れ子のクラス・インターフェース | `MainActivity.Inner.work` / `LegacyHelper.Listener.onOther` |
| `companion object`（名前があっても） | 外側のクラス名（`MainActivity.create`） |
| `object` の宣言 | その名前（`Registry.register`） |
| 無名オブジェクト（`object : Runnable { ... }`）・Java の無名クラス・enum の定数の本体 | 外側の名前のあるクラス（`MainActivity.run`） |
| トップレベルの関数 | ファイル名（`Utils.kt` の `topLevel` は `Utils.topLevel`） |
| コンストラクタ・`init` | `<init>`（`Session.<init>`） |

- オーバーロードは同じメッセージになります。Kotlin の `$` は `\$` にします
- 呼び出しごとのタグは、Timber の DebugTree が付けるクラス名です

### 対象にするモジュール

そのモジュール自身の `build.gradle` / `build.gradle.kts` に、Timber（`com.jakewharton.timber:timber`）を `implementation` / `api`（古い `compile` も）で宣言しているモジュールのファイルだけに足します。

| 書き方 | 例 |
|---|---|
| Groovy に直接 | `implementation 'com.jakewharton.timber:timber:5.0.1'`、`implementation "com.jakewharton.timber:timber:$timberVersion"`、`implementation group: 'com.jakewharton.timber', name: 'timber', version: '5.0.1'` |
| Kotlin Script に直接 | `implementation("com.jakewharton.timber:timber:5.0.1")` |
| バージョンカタログ | `implementation(libs.timber)`、`api(libs.jakewharton.timber)`（別名 `jakewharton-timber`）、`implementation(libs.bundles.logging)`（バンドル） |

- バージョンカタログは `gradle/libs.versions.toml`（アクセサー `libs`）のほか、ほかの `*.versions.toml` と、settings の `versionCatalogs { create("deps") { from(files("…")) } }` で付けた名前も読みます（[バージョンカタログ](https://developer.android.com/build/migrate-to-catalogs)）
- コメントの中の宣言は数えません。`compileOnly`（実行時に無いおそれ）・`runtimeOnly`（コンパイルに入らない）は数えません
- **一部のバリアントだけ**（`debugImplementation`・`freeImplementation` など）: そのファイルが入るバリアントのうち、どれか 1 つで Timber を使えれば足します。使えないバリアントがあるときは「Timber の依存は debug のバリアントだけにあります（release ではコンパイルできません）」のように理由の欄に示します（[依存関係の設定](https://developer.android.com/build/dependencies#dependency_configurations)）。`--variant` を指定したときは、そのバリアントで使えるファイルだけに足します
- テストのファイル（`--include-tests`）は、`testImplementation` / `androidTestImplementation` の宣言も数えます
- **依存先のモジュールの `api` から届く Timber は数えません**。たとえば `:feature` が `implementation project(':core')` で、`:core` が `api(libs.timber)` のとき、`:feature` は対象外にして注意を出します
- Timber のないモジュールのファイルは、関数ごとの一覧には出しません。件数とモジュール名を注意に出し、ファイルごとに HTML の「書き換えないファイル・注意」のタブ（JSON の `skippedFiles`）に出します

### 対象にする関数

| 関数 | 既定 | 変えるオプション |
|---|---|---|
| 本体のある関数・メソッド（`private` を含む） | 足す | `--exclude-private` で `private` を外す |
| コンストラクタ（Kotlin の `init`・セカンダリコンストラクタ、Java のコンストラクタ） | 足さない | `--include-constructors` |
| `@Composable` の関数（再コンポーズのたびに出るため） | 足さない | `--include-composable` |
| `toString` / `equals` / `hashCode`（ログの出力の中で呼ばれて多くなるため） | 足さない | `--include-object-methods` |
| 本体のない関数（`abstract`・インターフェース・`external`）、ローカル関数（関数の中の関数）、無名関数・ラムダ、プロパティの `get()` / `set()` | 扱わない | ― |
| テストのファイル | 足さない | `--include-tests` |
| どのバリアントにも入らない場所（ビルド外）のファイル | 足さない | ― |

- テストのソースセットと「ビルド外」は、共通モジュール `android-common/android_variants.py` で Gradle の設定から決めます（[ビルドバリアントの設定](https://developer.android.com/build/build-variants)）。一部のバリアントだけに入るファイル（`src/paid/` など）には、HTML・CSV にバリアントを示します

### 足す位置と形

| 元の形 | 足した後 |
|---|---|
| `fun a() {` の次の行から本体 | `{` の次の行に、本体の 1 行目と同じ字下げで足す |
| `fun a() { // コメント` | コメントの行の次に足す |
| `fun a() {}` / `fun a() { }` | `{`・ログ・`}` の 3 行にする |
| `fun a() { count = 0 }`（1 行の本体） | `{` の後ろで改行してログを足し、本体の文と `}` をそれぞれ次の行に送る |
| Java のコンストラクタで、最初の文が `super(...)` / `this(...)` | その文の後ろに足す（Java ではこれらの呼び出しが最初の文でなければならないため） |
| Kotlin の式本体 `fun a(): Int = x`（戻り値の型あり） | `fun a(): Int {` ／ ログ ／ `return x` ／ `}` にする（「式をブロックにして追加する」） |

- 字下げの 1 段は、ファイルの行頭にタブが多ければタブ、そうでなければ空白 4 つです
- 改行（LF / CRLF）・BOM・ファイルの最後の改行の有無はそのまま残します。文字コードは UTF-8 だけを扱います

### 書き換えないもの（「要確認」）

| 理由 | 例 |
|---|---|
| 式本体で戻り値の型が書かれていない（ブロックにすると `return` の型を書く必要があるため） | `fun untyped() = count + 1` |
| 式本体の式の終わりを決められない | 括弧が閉じていないなど |
| 最初の文が `contract { }`（contract は本体の最初の文でなければならないため。[Contracts](https://kotlinlang.org/api/core/kotlin-stdlib/kotlin.contracts/contract.html)） | `fun isReady(v: Any?): Boolean { contract { ... } ... }` |
| 別の `Timber` を import しているファイル | `import com.example.vendor.Timber` |

### `import timber.log.Timber`

- ファイルに `import timber.log.Timber`（または `import timber.log.*`）がなければ、目印付きで足します（`import timber.log.Timber // android-add-log`）
- 位置は import の並び（名前の順）の中です。import がなければ `package` の後ろ（空行を挟む）、`package` もなければ `@file:` のアノテーションの後ろかファイルの先頭です
- ログを 1 つも足さないファイルには足しません

### 二重に足さない・行番号を直す

本体の最初の文（`{` の後ろのコメントは飛ばす）が、目印の付いた `Timber.v(...)` / `if (Timber.treeCount…` の行なら、新しくは足しません。

- その行（目印まで）が、今足す行（接頭辞・クラス名.関数名・ファイル名・行番号・呼び出し元の有無・Timber のバージョンによる書き方）と同じなら「すでにある」にします
- 違えば「行番号などを直す」にして、その行を今の形に書き換えます。ログを足した後にコードを編集して行がずれたとき、関数・ファイルの名前や `--prefix` を変えたとき、`--no-caller` の有無を変えたとき、以前の版で足したもの（末尾のリンク・呼び出し元がない）は、もう一度実行すると直ります
- 行番号は、その回に足す・直す変更をすべて当てた後の行で決めます。そのため、ログのない関数が残っているファイルでは、それらに足す分だけ既存のログの行番号も直ります。HTML で一部だけを選んで `--select` で当てたときも、選んだ変更だけを当てた後の行になります（HTML のプレビューの行番号は、すべてを選んだときのものです）
- 手で書き換えた行も、`Timber.v(` / `if (Timber.treeCount` で始まり目印があれば、今の形に戻します（目印を消した行は、このツールのログとはみなしません）

## 消す（`--remove`）

- 目印の付いた行のうち、`Timber.v(` か `if (Timber.treeCount` で始まる行（呼び出し元を付けた形・付けない形）を、行ごと消します。接頭辞が何でも（付いていなくても）消します。それ以外の形の行（目印はあるが手で書き換えたもの）は消しません
- 目印の付いた `import timber.log.Timber` は、ほかに `Timber` を使っていなければ消します（足したときの空行も消します）。目印のない import は残します
- 式本体をブロックにしたもの・1 行の本体を複数行にしたものは、ブロックの形のまま残ります（ログの行だけを消します）
- `--remove` は、テスト・ビルド外のファイルも含めて目印を探します（`--include` / `--exclude` / `--lang` で絞れます）

## HTML の操作

- 上のカード: 言語ごとの「追加する」（`--remove` では「消す」）件数と、選んだ変更の件数。言語のカードをクリックすると表示を切り替えます（`--lang` の結果と同じになります）
- タブ: 「追加・修正するもの」（追加する・式をブロックにして追加する・行番号などを直す）、「追加しないもの（すでにある・要確認・対象外）」、「書き換えないファイル・注意」。追加しないものには理由を出します
- 「書き換えないファイル・注意」: ファイルごとに理由を出します。理由は、テストのファイル・ビルド外・`--variant` のバリアントに入らない・Timber のないモジュール（モジュール名つき）・`--lang` で外した・UTF-8 で読めない・ログを足す候補の関数が見つからない・`{` と `}` の数が合わない（関数を見落としている可能性）です。「ログが付かないファイルがある」ときは、まずここを見てください。言語のカードの切り替えも効きます
- 検索欄: ファイルのパス・「クラス名.関数名」・メッセージ・理由を、大文字と小文字を区別せずに部分一致で探します。入力している間は、3 つのタブをまとめて探し、各行に「追加・修正する」「追加しない」の印を付けます。表示を絞るだけなので、選択と「選択を保存」には影響しません（CLI に当たる指定はありません）。入力中の「表示中をすべて選ぶ」「表示中の選択を外す」は、検索結果のうち表示している言語の変更に効きます
- ファイルごとに、変更の前後の行（`-` / `+`）を表示します。import を足すファイルには印を付けます。チェックボックスで当てる変更を選びます
- 「選択を保存」で、選んだ変更（表示している言語のもの）を `add-log-selection.json` に保存します（ブラウザのダウンロード。ネットワークは使いません）。`--select` に渡すと、その変更だけを当てます

## 出力

- 差分（`add-log.patch`）: unified diff。パスは `a/<ルートからの相対パス>` / `b/…` なので、対象のルートで `git apply` / `patch -p1` で当てられます
- CSV の列: `id, state, selected, lang, file, line, name, category, private, variants, before, after, reason, message`（`name` は「クラス名.関数名」、`message` は接頭辞を付けた実際のメッセージ）（列を足すときは末尾に足します）
- JSON: `meta`（`tool`・`mode`（`add` / `remove`）・対象・指定・接頭辞 `prefix`・Timber を宣言しているモジュール `timberModules`・状態ごとの件数 `states`・書き換えないファイルの数 `skipped`・選んだ件数・注意 `warnings` など）、`changes`（変更ごとの `id`・状態・言語・場所・「クラス名.関数名」`name`・実際のメッセージ `message`・種類 `category`・前後の行 `lines`・理由・選んだか）、`importFiles`（import を変えるファイル）、`skippedFiles`（書き換えないファイルごとの `file`・`lang`・理由の種類 `kind`（`test` / `outside` / `variant` / `noTimber` / `lang` / `unreadable` / `noFunctions` / `unbalanced`）・理由 `reason`・補足 `detail`。`--remove` では空です）
- `--select` の JSON: `{"tool": "android-add-log", "ids": ["<パス>:<行>:<クラス名.関数名>", ...]}`（接頭辞を変えても同じ id です）

## 制限事項

- 構文の解析は正規表現と括弧の対応による軽量なものです（コンパイラは使いません）。サンプルでは、書き換え後の Kotlin・Java がコンパイルできることを確かめていますが、書き込んだあとは必ずビルドで確かめてください
- Kotlin の式本体の終わりは、改行の前後の記号（行末の演算子・`.`・`?:`・`else` など）で決めます。行頭の `+` / `-` などで続けた式は、Kotlin でも別の文になるので、同じく終わりとみなします
- 戻り値の型を推論に任せた式本体は書き換えません（型が分からないため）
- 呼び出し元は、スタックトレースの 1 つ上のフレームをそのまま出すので、期待する「呼び出し元」と違うことがあります。ラムダの中からの呼び出しは `…$lambda$0` / `invoke`、コルーチンの再開は kotlinx.coroutines の内部（`invokeSuspend` / `resumeWith`）、既定値のある引数を省いた呼び出しは `foo$default`、Java の合成メソッドは `access$000` などになります。画面の操作・ライフサイクルから呼ばれる関数は、Android フレームワークのクラスになります。`inline` 関数の扱いは上の「呼び出し元」の項を見てください。VM がフレームを省くこともあります（[`Throwable.getStackTrace`](https://developer.android.com/reference/java/lang/Throwable#getStackTrace())）
- R8 で難読化・最適化したビルドでは、呼び出し元のクラス名・関数名が短い名前になり、行番号が消えることもあります（[コードの圧縮・難読化](https://developer.android.com/build/shrink-code#retracing)）。verbose のログはふつうデバッグビルドで見るので、影響は小さいと考えています
- Timber のバージョンは、`ext` の変数・`buildSrc` の定数で書いたものは読めません（Kotlin の書き方を Timber 5 にして注意を出します）
- Kotlin の文字列テンプレート（`"${map["{"]}"` のように、`${ }` の中に `{` `}` を含む文字列を入れ子にしたものを含む）・Java のテキストブロックの中の `{` `}` は、括弧として数えません。コメント・文字列を除いても `{` と `}` の数が合わないファイルは、関数を正しく見つけられていない可能性があるため、ファイル名を「注意」として出します
- `inline` 関数・`suspend` 関数・拡張関数にも足します。`inline` 関数では、呼び出し元ごとにログの呼び出しが展開されます（呼ぶ場所が多いと、そのぶんコードが増えます）。DebugTree のタグも、展開された先（呼び出し元）のクラス名になります
- Java の `record` のコンパクトコンストラクタ、Kotlin のプライマリコンストラクタ（本体がない）には足しません。`init` ブロックがあれば `--include-constructors` でそこに足します
- 足すログは呼び出しのたびに出ます。頻繁に呼ばれる関数（`onDraw`・`getView`・`RecyclerView.Adapter` のバインドなど）では大量になるので、`--include` / `--exclude` や HTML の選択で絞ってください
- Timber の依存は、各モジュールの `build.gradle(.kts)` の `dependencies { }` を文字列として読んで判定します。`ext` の変数（`implementation deps.timber`）・`buildSrc` の定数・規約プラグインや `allprojects { }` で足した依存は読めないため、そのモジュールは対象外になります
- run-all には組み込んでいません（解析ではなく書き換えのツールのため）

## ファイル構成

| ファイル | 内容 |
|---|---|
| `add_log.py` | 本体 |
| `template.html` | HTML のテンプレート（データを埋め込んで出力します） |
| `test_add_log.py` | テスト（`python3 -m unittest test_add_log`） |
| `testdata/sample/` | 足すケースを集めたダミーのプロジェクト（Timber の宣言の書き方が違う複数のモジュール（Groovy・KTS・カタログの別名とバンドル・`debugImplementation`・依存先の `api` だけ）、式本体・1 行の本体・コメント付きの `{`・無名オブジェクト・enum の定数の本体・contract・`@Composable`・別の Timber・CRLF・BOM・最後の改行なし・フレーバー・テスト・ビルド外など） |
| `testdata/expected.patch` | サンプルの期待する差分 |
