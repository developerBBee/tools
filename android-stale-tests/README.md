# android-stale-tests

Android プロジェクトの `test` / `androidTest` ソースセットから、メンテナンスされておらず**コンパイル・実行できない可能性が高いテスト**を静的に検出し、ブラウザでローカルに開ける単一 HTML のレポートに一覧化するツールです。CSV と JSON でも出力できます。

- **Python 3.8 以上の標準ライブラリだけ**で動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。出力される HTML も、外部 CDN やネット接続を使いません
- 対象プロジェクトのファイルは読むだけで、削除や書き換えはしません。直すか消すかは、レポートを見て開発者が判断します
- ビルドせずに、ソース・リソース・Gradle ファイルを直接解析します。ビルドが通らない状態のプロジェクトにも使えます
- **ビルドバリアント（フレーバー × ビルドタイプ）を考慮します**。テストを、それがコンパイルされるバリアントごとに判定して合わせます（下記「ビルドバリアントの扱い」）
- 同じリポジトリの `android-common/` を使います。`android-stale-tests/` だけをコピーせず、リポジトリごと（少なくとも `android-common/` も一緒に）置いてください

## 使い方

```sh
python3 stale_tests.py /path/to/AndroidProject -o stale-tests.html
open stale-tests.html   # macOS の場合
```

| オプション | 説明 |
|---|---|
| `-o, --output` | 出力する HTML のパス（既定: `stale-tests.html`） |
| `--csv PATH` | 検出結果を CSV でも出力します。検出 1 件ごとに 1 行で、検出のないファイルも 1 行出します（BOM 付き UTF-8）。「コンパイルされるバリアント」「指摘が当てはまるバリアント」の列は、すべてのバリアントなら空です |
| `--json PATH` | すべての判定結果を JSON でも出力します |
| `--exclude GLOB` | 除外するパスを、ルートからの相対パスの glob で指定します。複数指定できます（例: `--exclude 'legacy/*'`） |
| `--project-package PKG` | プロジェクトのパッケージとして扱う接頭辞を追加します。複数指定できます（下記） |
| `--external-package PKG` | プロジェクト外（社内ライブラリなど）として扱うパッケージの接頭辞です。複数指定できます（下記） |
| `--git` | git の履歴から各ファイルの最終更新日を読み、テスト対象より長く更新されていないテストを示します |
| `--stale-days N` | `--git` で「対象より古い」とする最終更新日の差（既定: 365 日） |
| `--variant NAME` | このビルドバリアント（例: `freeDevDebug`）でコンパイルされるテストだけを、このバリアントで判定します。省略すると、すべてのバリアントでそれぞれ判定して合わせます。アプリモジュールのバリアント名だけを指定できます。知らない名前のときは候補を表示して終了します（終了コード 2） |
| `--list-variants` | モジュールごとのビルドバリアントの一覧を表示して終了します |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q` | 進捗とサマリーの表示を抑制します |

`--git` は、ローカルの `git log` を読むだけです（`fetch` などの通信はしません）。

## 解析の対象

- モジュール: `build.gradle` / `build.gradle.kts` があるディレクトリ
- テストのソースセット: `src/test*`（`testDebug`・`testFreeDebug` など）、`src/androidTest*`、`src/sharedTest*`。`sourceSets { test.java.srcDirs += ... }` で追加したディレクトリ（`src/` の外を含む）も読みます。`test` と `androidTest` の両方に登録されたディレクトリは、両方の共有として扱います
- どのソースセットに属するかは、`android-common` で Gradle のフレーバー・ビルドタイプ・`sourceSets` を読んで決めます（ディレクトリ名の文字列では決めません）
- 参照先として読むもの: すべてのソースセットの Kotlin / Java / AIDL、`res/`（values・layout・navigation など）、`AndroidManifest.xml`、Gradle ファイル、バージョンカタログ（`gradle/*.versions.toml`）、`buildSrc` や `build-logic` などのビルドロジック
- `build/` などの生成物のディレクトリは読みません

## 検出するもの

### エラー（コンパイル・実行できない可能性が高い）

| ルール | 内容 |
|---|---|
| 見つからない import | プロジェクト内のパッケージを指しているのに、クラス・関数・パッケージが見つからない |
| 参照できないクラス | クラスはあるが、別のモジュールのテストや別のテストソースセット（`test` から `androidTest` のクラスなど）にしかない |
| 生成元がない生成クラス | ViewBinding（`XxxBinding`）のレイアウトや、Safe Args（`XxxDirections` / `XxxArgs`）の遷移先が見つからない |
| 存在しないメンバー | `Foo.bar` / `Foo::bar` / `Foo().bar` / `new Foo().bar` のように、プロジェクト内のクラス・object・companion・enum・Kotlin のファイル（`FooKt`）にないメンバーを使っている |
| android.support の残り | AndroidX に移行済み（`android.useAndroidX=true` か androidx の依存がある）なのに `android.support` を import している |
| Kotlin synthetics | `kotlinx.android.synthetic` を使っている（プラグインを適用している場合は警告） |
| 古い testInstrumentationRunner | AndroidX に移行済みなのに `android.support.test` のランナーを指定している（ソースセット単位） |

### 警告（要確認）

| ルール | 内容 |
|---|---|
| 存在しないメンバー（変数経由） | 型がプロジェクト内のクラスの変数（`val repo: Repo`、`mockk<Repo>()`、`Repo repo = ...` など）から、存在しない関数・プロパティを呼んでいる |
| 見つからないクラス名 | import も、同じパッケージ・プロジェクト内のワイルドカード import 先の宣言もないクラス名を使っている |
| 存在しないリソース | `R.string.x` などがプロジェクト内のどの `res/` にもない |
| 依存関係にないライブラリ | import しているテストライブラリ（JUnit・Mockito・MockK・Robolectric・Espresso・Truth など）が、そのモジュールの依存関係に見つからない、または別のテストソースセット用（`testImplementation` だけで `androidTest` から使っているなど）にしかない |
| JUnit 5 が有効になっていない | JUnit 5 のテストがあるのに `useJUnitPlatform()` も android-junit5 プラグインもない（テストが黙って実行されない） |
| Robolectric なしの Android テスト | `src/test` で `AndroidJUnit4`・`ApplicationProvider`・`InstrumentationRegistry` を使っているのに Robolectric の依存がない |
| android.test の古い API | `AndroidTestCase` などの `android.test` の API。API 28 以降は `useLibrary 'android.test.base'` などが必要（指定がある場合は情報） |
| testInstrumentationRunner がない | `androidTest` があるのに `testInstrumentationRunner` の指定がない（ソースセット単位） |
| ビルドに含まれないテスト | どのソースセットにも登録されていないディレクトリ（`src/sharedTest` を `srcDirs` に足していないなど）や、どのバリアントのテストにも使われないソースセット（存在しないフレーバー名の `src/testOld` や、`testBuildType` でない `src/androidTestRelease` など）にあるテスト。コンパイル・実行されないので、他の判定はしません |

### 情報（メンテナンス状態の手がかり）

| ルール | 内容 |
|---|---|
| 無効化されたテスト | `@Ignore` / `@Disabled` が付いている。クラス全体か、すべてのテストが無効なら状態は「無効化済み」 |
| テストがない | 名前は `〜Test` なのに `@Test` などが 1 つもない |
| 雛形のテスト | `ExampleUnitTest` / `ExampleInstrumentedTest` |
| テスト対象が見つからない | `FooTest`・`FooInstrumentedTest`・`FooSpec` などの `Foo` にあたるクラス・ファイル・関数が、プロダクションコードに見つからない（前方・後方一致も見ます） |
| JUnit 3 形式 | `junit.framework.TestCase` を継承している |
| 対象より古いテスト | （`--git`）テスト対象のファイルの最終更新より、テストの最終更新が `--stale-days` 日以上古い |

### ファイルの状態

| 状態 | 意味 |
|---|---|
| 壊れている可能性が高い | エラーが 1 件以上ある |
| 要確認 | 警告が 1 件以上ある |
| 無効化済み | エラーも警告もなく、クラス全体かすべてのテストが無効化されている |
| 問題は見つからない | 上のどれでもない（情報だけのものを含む） |

`@Test` のない補助クラス（`TestData` など、名前が `〜Test` でないもの）は「ヘルパー」として区別し、HTML では既定で表示しません。

### プロジェクトのパッケージの判定

「見つからない import」は、import 先がプロジェクトのパッケージのときだけ判定します。プロジェクトのパッケージは、次のものとその下位のパッケージです。

- `build.gradle` の `namespace` / `applicationId`、`AndroidManifest.xml` の `package`
- ソースで宣言されているパッケージのうち、3 階層以上のもの（`com.example.app` など）
- `--project-package` で指定したもの

社内ライブラリなど、プロジェクトと同じ接頭辞の外部のパッケージがある場合は、`--external-package` で除外してください。

## ビルドバリアントの扱い

Android のテストは、バリアントごとにコンパイルされます。`src/testFree/` のテストは `free` のバリアントの単体テストにだけ入り、`src/androidTest/` は `testBuildType`（既定は `debug`）のバリアントにだけ入ります。テストから見えるプロダクションコード・依存関係も、バリアントで変わります（[ビルド バリアントを設定する](https://developer.android.com/build/build-variants)、[テストの詳細設定](https://developer.android.com/studio/test/advanced-test-setup)、[ビルド依存関係を追加する](https://developer.android.com/build/dependencies)）。

そのため、このツールは次のように判定します。

1. `build.gradle(.kts)` からバリアントの一覧と、各バリアントに入るソースセットを求めます（`android-common`）
2. テストのファイルごとに、そのファイルがコンパイルされるバリアントを求めます
3. import・クラス名・メンバー・依存ライブラリを、**それぞれのバリアントで**、そのバリアントに入るソースセット（`main`・フレーバー・ビルドタイプ・その組み合わせ）と、そのバリアントで有効な依存関係（`testFreeImplementation` など）から解決します
4. 一部のバリアントでだけ解決できないものは、「（paid のバリアントで発生）」のように**どのバリアントで起きるか**を付けて報告します

たとえば、`src/test/` のテストが `src/free/` にだけあるクラスを使っていると、`paid` のバリアントでは単体テストがコンパイルできません。従来の「全ソースセットを足し合わせる」判定では見逃していたものです。逆に、`src/testPaid/` のテストが `src/paid/` のクラスを使うのは正しいので、指摘しません。

- **既定（`--variant` なし）**: すべてのバリアントで判定して合わせます。一部のバリアントでだけ当てはまる指摘と、そのファイルがコンパイルされるバリアントを表示します
- **`--variant NAME`**: そのバリアントでコンパイルされるテストだけを、そのバリアントで判定します。他のバリアントだけにあるテスト・ビルド外のテストは出しません
- HTML の左の欄の「ビルドバリアント」で選んだ結果は、`--variant` で出力した結果と同じになります
- Gradle ファイルからバリアントを読めない場合は、従来どおりすべてのソースセットを合わせて判定します

## HTML レポートの操作

| タブ | 内容 |
|---|---|
| ファイル | 状態・ファイル・テスト数・検出の件数・主な内容。行をクリックすると、検出内容を行番号とコードの行つきで表示します。見出しをクリックすると並べ替えます |
| ソースセット別 | モジュールとソースセットごとの、テストファイル数・テスト数・状態の内訳と、壊れている可能性が高いファイルの割合。ソースセット単位の検出も表示します。行をクリックすると、そのソースセットのファイルに絞り込みます |
| ルール別 | ルールごとの件数と説明。行をクリックすると、そのルールで検出されたファイルに絞り込みます |

- 上部の状態のカードをクリックすると、その状態の表示を切り替えます（「問題は見つからない」は既定で非表示です）
- 左の欄で、ビルドバリアント・検出ルール・種類（テスト / ヘルパー）・ソースセット・モジュールで絞り込めます。バリアントを選ぶと、そのバリアントでコンパイルされるテストと、そのバリアントで当てはまる指摘だけで状態と件数を数え直します
- 一部のバリアントでだけコンパイルされるファイル・当てはまる指摘には、バリアントの印を付けます。ビルドに含まれないファイルには「ビルド外」の印を付けます
- 「CSV」ボタンで、現在の絞り込み結果を書き出します
- `/` で検索欄へ移動します

## 制限事項（ビルドせずに解析するため）

- 正規表現ベースの軽量な解析です。型推論・オーバーロード解決・可視性（`private` / `internal`）の判定はしません。**最終的な判断は、実際にビルド・実行して行ってください**
- 外部ライブラリの中身は分からないため、外部のクラスのメンバーや、外部のクラスを継承したクラスのメンバーは調べません（親クラスが外部のものは「不明」として検出しません）
- 「見つからないクラス名」は、外部のパッケージのワイルドカード import（`import io.mockk.*` など）があるファイルでは調べません。`import org.junit.Assert.*` のようなクラスのワイルドカードは対象です
- 「存在しないメンバー（変数経由）」は、ファイル内で型が 1 つに決まる変数だけを対象にします。ラムダの `it`、`verify(repo).load()` のような戻り値経由の呼び出しは調べません
- アノテーションプロセッサ・KSP などで生成されるクラス（`R`・`BuildConfig`・`Dagger〜`・`Hilt_〜`・`〜_Factory`・`〜_Impl`・`〜JsonAdapter` など）は、存在するものとみなします。ViewBinding と Safe Args だけは生成元を確認します
- 生成されたソース（`build/generated`）は読みません
- バリアントごとの判定は、クラス・メンバー・依存ライブラリが対象です。リソース（`R.string.x`）とトップレベルの関数・import のパッケージの存在は、すべてのソースセットを合わせて判定します
- `buildSrc`・`build-logic`・`apply from:` などで追加するフレーバーやソースセットの設定は読みません（依存関係は、すべてのモジュールにあるものとみなします）。Gradle の読み方の限界は `android-common/README.md` を参照してください
- `--variant` はアプリモジュールのバリアント名で指定します。ライブラリモジュールのテストは、そのバリアントから選ばれるライブラリのバリアント（`matchingFallbacks` などを考慮）で判定します
- 存在しないリソースは、プロジェクトの `res/` だけを見ます。ライブラリのリソースを `R` 経由で参照している場合は誤検出になるため、警告にしています。`resValue` で生成するリソースも対象外です
- 依存関係は、モジュールの Gradle ファイル・バージョンカタログ・`ext` の値・`project(...)` の依存先をたどって、ライブラリ名のキーワードで照合します。ルートの `subprojects {}`・`buildSrc`・`build-logic`・`apply from:` で読む Gradle ファイルに書かれた依存は、すべてのモジュールにあるものとみなします。解決できない書き方の依存がある場合は、判定しません
- モジュール間の依存（`app` が `core` に依存しているか）は見ません。プロダクションコードのクラスは、どのモジュールからも参照できるものとして扱います
- `@Test` の数は、アノテーションの数で数えます。Kotest は、テストの数を数えません

## 開発

```sh
python3 -m unittest -v test_stale_tests.py
```

`testdata/sample/` はテスト用のダミーのプロジェクトです。ビルドバリアントの判定は、`android-common/testdata/variant-sample/`（ケースは `CASES.md`）に対する期待値を `testdata/variant-expected.json` に書いて確かめます。各テストファイルの期待する状態・種類・テスト数・検出ルールを `testdata/sample/expected.json` に書いていて、実際の判定と完全に一致することを確かめます。判定のしかたを変えたときは、サンプルと期待値も更新してください。

## ファイル構成

- `stale_tests.py` — 走査・判定・出力
- `template.html` — HTML レポート（`stale_tests.py` がデータを埋め込んで出力します）
- `test_stale_tests.py` / `testdata/` — テスト
