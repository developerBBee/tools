# android-mermaid

Android プロジェクト（Kotlin / Java）のソースから、[Mermaid](https://mermaid.js.org/) の設計図と API ドキュメントを作るツールです。

- **クラス図**: パッケージ間の依存の概要と、パッケージごとのクラス図
- **画面遷移図**: Activity / Fragment / ダイアログの遷移
- **ER 図**: Realm のモデルと、SQLite の `CREATE TABLE`
- **API ドキュメント**: Retrofit のインターフェースから作る OpenAPI 3.0 の YAML と一覧表

次の点は、このリポジトリのほかのツールと同じです。

- **Python 3.8 以上の標準ライブラリだけ**で動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。`--html` で出力する HTML にも mermaid.js を埋め込んでいるので、外部の CDN やネット接続は使いません
- 対象プロジェクトのファイルは読むだけで、書き換えはしません
- ビルドせずに、ソースを正規表現ベースで直接解析します

## 使い方

```sh
# バリアントの一覧を表示
python3 mermaid_diagrams.py /path/to/AndroidProject --list-variants

# バリアントを指定して出力（HTML も出力）
python3 mermaid_diagrams.py /path/to/AndroidProject --variant freeProdDebug -o mermaid-out --html
open mermaid-out/diagrams.html   # macOS の場合

# MainActivity の周辺 2 段だけのクラス図
python3 mermaid_diagrams.py /path/to/AndroidProject --only class --focus MainActivity --depth 2
```

| オプション | 説明 |
|---|---|
| `-o, --output` | 出力先のディレクトリ（既定: `./mermaid-out`） |
| `--variant` | 解析するビルドバリアント（例: `freeProdDebug`）。省略すると、フレーバーのある最初の debug のバリアントを解析し、そのことを表示します |
| `--list-variants` | 見つかったバリアントをモジュールごとに表示して終了します |
| `--only` | 作る図の種類をカンマ区切りで指定します: `class,screen,er,api`（既定: すべて） |
| `--focus` | クラス図を、このクラス（単純名か完全修飾名）の周辺だけにします。複数指定できます |
| `--depth` | `--focus` からたどる段数（既定: 1） |
| `--members` | クラス図に表示するメンバー: `nonprivate`（private 以外。既定）/ `all` / `none` |
| `--max-members` | 1 クラスに表示するメンバーの上限（既定: 15） |
| `--src-dir` | 解析に加えるソースディレクトリ（ルートからの相対パス）。複数指定できます |
| `--exclude` | 除外するパス（ルートからの相対パスの glob）。ソースのほか、マニフェストやナビゲーション・レイアウトの XML にも効きます。複数指定できます（例: `--exclude 'legacy-module/*'`） |
| `--html` | mermaid.js を埋め込んだ単一 HTML（`diagrams.html`）も出力します |
| `--title` | 出力に表示するタイトル（既定: ルートディレクトリ名） |
| `-y, --yes` | 出力先に既存のファイルがあっても、確認せずに上書きします |
| `-q, --quiet` | 進捗の表示を抑制します |

出力先に前回の出力があるときは、上書きしてよいか確認します。端末以外（CI やパイプ）から実行するときは `-y` を付けてください。

## 出力

| ファイル | 内容 |
|---|---|
| `README.md` | 解析の概要（バリアント、モジュール、ファイル数、文字コード）、警告、図の索引 |
| `classes.md` | パッケージ間の依存と、パッケージごとのクラス図 |
| `screens.md` | 画面遷移図 |
| `er.md` | ER 図（Realm のスキーマごと、SQLite のヘルパークラスごと） |
| `api.md` | API の一覧表 |
| `openapi.yaml` | OpenAPI 3.0.3 の YAML |
| `mmd/*.mmd` | 図ごとの Mermaid のコード（前回の `.mmd` は消してから書き出します） |
| `diagrams.html` | `--html` のときだけ。すべての図を見られる単一 HTML |

`.md` は Mermaid のコードブロック（` ```mermaid `）で書いているので、Mermaid に対応したエディターやリポジトリのビューアーでそのまま図として表示されます。

> **注意**: 出力には、クラス名・メソッド名・テーブル名・API のパスなど、対象プロジェクトの構造が含まれます。Mermaid Live Editor などの**外部の Web サイトに貼り付けないでください**。図を見るときは `--html` の出力か、社内で許可されたローカルのツールを使ってください。

### HTML の操作

- 左の一覧から図を選びます。上の検索欄で、図の名前を絞り込めます（`/` で検索欄へ移動）
- マウスホイールで拡大・縮小、ドラッグで移動します。「全体」ボタン（`f`）で画面に合わせます
- 「Mermaid のコード」でコードを表示し、「コードをコピー」でコピーできます。「SVG を保存」で図を SVG ファイルとして保存できます
- API の一覧表は、見出しのクリックで並べ替え、表の上の検索欄で絞り込めます
- URL の `#` のあとに図のキー（例: `diagrams.html#screens`）を付けると、その図を開きます

Mermaid は、既定では 50,000 文字または 500 本の矢印を超える図を描きません（[Mermaid の設定のリファレンス](https://mermaid.js.org/config/schema-docs/config.html) の `maxTextSize` と `maxEdges`）。`diagrams.html` はこの上限を引き上げて描きますが、`.md` を別のビューアーで表示すると、大きな図は描かれないことがあります。上限を超える図には、HTML の一覧に「大」と表示し、図の説明に注意書きを付けます。そのときは `--focus` で範囲を絞ってください。

## 解析のしかた

### ビルドバリアントとソースセット

`build.gradle` / `build.gradle.kts` から、次のものを読みます。

- `flavorDimensions`、`productFlavors`、`buildTypes`（Groovy の `free { … }`、KTS の `create("free") { … }` / `getByName("release") { … }` など）
- `sourceSets` の `java` / `kotlin` / `res` の `srcDirs`、`srcDir`、`setSrcDirs` と `manifest.srcFile`。`=` は置き換え、`+=` や `srcDir(...)` は追加として扱います
- `buildConfigField`（`BuildConfig.API_URL` などの値を、API の `servers` や定数の解決に使います。どのモジュールの `BuildConfig` かは、参照元の `import` とパッケージから決めます）
- `matchingFallbacks`・`missingDimensionStrategy`（アプリのバリアントで、ライブラリのどのバリアントを使うかを決めます）

Gradle の解析は共通モジュール [`android-common/android_variants.py`](../android-common/README.md) を使います。
`--variant` に指定できるのは、アプリのモジュールのバリアント（`--list-variants` で「アプリ」と表示されるもの）です。
ライブラリのモジュールは、アプリのバリアントに対応するバリアントで解析します（決められない次元は警告に出します）。

指定したバリアントについて、次のソースセットを解析します（Android Gradle プラグインと同じ組み合わせです。[ビルドバリアントを設定する](https://developer.android.com/build/build-variants#sourcesets)）。

`main`、各フレーバー（`free`、`prod`）、フレーバーの組み合わせ（`freeProd`）、ビルドタイプ（`debug`）、バリアント（`freeProdDebug`）

`test` / `androidTest` のソースセットや、`build/` などの生成物は解析しません。ソースセットの優先度は、バリアント ＞ ビルドタイプ ＞ フレーバーの組み合わせ ＞ 1 つ目の次元のフレーバー ＞ … ＞ `main` です。同じ名前のナビゲーションのグラフや、`buildConfigField` の値は、優先度の高いほうを使います。マニフェストの `tools:node="remove"` で取り除いた Activity は、画面として扱いません。Gradle のファイルがない Eclipse ADT の構成（ルートの `src/`、`res/`、`AndroidManifest.xml`）にも対応しています。

ソースファイルの文字コードは、UTF-8（BOM 付きも含む）として読めなければ Shift_JIS（CP932）として読みます。CP932 として読んだファイルの数は、`README.md` の概要と警告に表示します。

### クラス図

- 最初に「パッケージ間の依存」の図を作り、そのあとパッケージごとにクラス図を作ります。ほかのパッケージのクラスは、灰色の点線の枠で表示します
- 関係の種類

| 線 | 意味 |
|---|---|
| `<\|--` | 継承 |
| `<\|..` | インターフェースの実装 |
| `-->` | プロパティ・フィールドとして持っている（`@Inject` のものはラベルに表示） |
| `..>` | 使っている（引数・戻り値・ローカル変数・静的呼び出しなど） |

- ステレオタイプ: `<<interface>>`、`<<abstract>>`、`<<object>>`、`<<enumeration>>`、`<<Activity>>`、`<<Fragment>>`、`<<Dialog>>`、`<<Dagger Module>>`、`<<Dagger Component>>`、`<<singleton>>`（静的な `getInstance()` を持つクラス）
- Dagger / Hilt の `@Binds` と `@Provides` から、インターフェースと実装の対応を読み取ります
- ジェネリクスは Mermaid の書き方（`List~String~`）で表示します

### 画面遷移図

`AndroidManifest.xml` の Activity と、Activity / Fragment / DialogFragment を継承したクラスを画面として扱い、次の遷移を探します。

| 書き方 | 例 |
|---|---|
| 直接の Intent | `Intent(this, DetailActivity::class.java)`、`new Intent(this, DetailActivity.class)`、Anko の `startActivity<DetailActivity>()` |
| 結果を受け取る遷移 | `startActivityForResult`、`registerForActivityResult` |
| ヘルパー関数 | `DetailActivity.start(context)`、`newIntent()`、`ProfileFragment.newInstance()` |
| 自作の Navigator / 基底クラス | 遷移を書いた関数（`AppNavigator.openCart()`、`BaseActivity.openSettings()`）を呼んでいる画面から線を引きます（4 段までたどります） |
| Fragment / ダイアログ | Fragment のインスタンスの生成、`DialogFragment.show()` |
| ViewPager / タブ | Adapter が作る Fragment を、Adapter を使っている画面から線でつなぎます |
| 暗黙的 Intent | `Intent("com.example.ACTION")` を、マニフェストの `<intent-filter>` の action と照合します |
| Navigation コンポーネント | `res/navigation/*.xml` の `<action>`、レイアウトの `app:navGraph`。同じ名前のグラフやレイアウトがモジュールをまたいである場合は、画面と同じモジュールのものを使います |

- 実線は直接の遷移、点線はヘルパーや暗黙的 Intent をたどって推定した遷移です
- 抽象クラスの基底 Activity に書いた遷移（オプションメニューなど）は、すべての子クラスに線を引く代わりに、基底クラスのノードから 1 本だけ引きます
- 遷移が 1 つも見つからない画面は、「遷移が見つからない画面」の枠にまとめます。到達できない画面か、検出できない書き方をしている画面です

### ER 図

**Realm**

- Java SDK（`extends RealmObject`、`implements RealmModel`、`@RealmClass`）と Kotlin SDK（`io.realm.kotlin`、`: RealmObject`）に対応しています
- `@PrimaryKey`（PK）、`@Index`、`@Required`、`@RealmField` / `@PersistedName`（保存名）、`@Ignore`、埋め込みオブジェクト（`EmbeddedRealmObject`、`@RealmClass(embedded = true)`）
- 他のオブジェクトへの参照は点線、埋め込みは実線です。`RealmList` は複数件として描きます。`@LinkingObjects` / `by backlinks(...)` の逆参照は「a ⇄ b」とラベルに書きます
- `@RealmModule` や Kotlin SDK の `RealmConfiguration(schema = setOf(...))` があるときは、スキーマごとに図を分けます

**SQLite（生の SQL）**

- `CREATE TABLE` を含む文字列を探します。`+` でつないだ文字列、定数（`ShopContract.TABLE_ORDERS` など）、Kotlin の文字列テンプレート（`$TABLE`）も展開します
- `REFERENCES` / `FOREIGN KEY` の外部キーは実線、列名（`customer_id` → `customers` など）から推定した関係は点線です
- `ALTER TABLE ... ADD COLUMN` で追加した列は「ALTER で追加」と表示します

### API ドキュメント（Retrofit）

- `@GET` / `@POST` / `@PUT` / `@DELETE` / `@PATCH` / `@HEAD` / `@OPTIONS` / `@HTTP`、`@Path`、`@Query`、`@QueryMap`、`@Header`、`@Headers`、`@Body`、`@Field`（form）、`@Part`（multipart）、`@Url` に対応しています
- パスの定数（`ApiPaths.USERS + "/{id}"`）を展開します。パスに直接書いたクエリ（`users?sort=desc`）はパラメーターとして分けます
- `Call<T>`、`Response<T>`、`Single<T>`、`Observable<T>`、`Deferred<T>`、`suspend fun` などから、レスポンスの型を取り出します
- DTO のクラスから `components.schemas` を作ります。ジェネリクスのラッパー型（`BaseResponse<List<ProductDto>>`）は、型引数ごとに別のスキーマ（`BaseResponse_ListProductDto`）にします
- フィールド名は Gson の `@SerializedName`、Moshi の `@Json`、kotlinx.serialization の `@SerialName`、Jackson の `@JsonProperty` を使います。enum の値も同じです。`transient` と `static` のフィールドは除外します
- Kotlin で、null 非許容で既定値のないプロパティを `required` にします。null 許容の型（`String?`、`List<String?>`、`AddressDto?`）には `nullable: true` を付けます（参照は `allOf` で包みます）
- `Retrofit.Builder().baseUrl(...)` の値（`BuildConfig` の定数も解決します）を `servers` にします。`/` で始まるパス（`@GET("/health")`）は、Retrofit と同じく baseUrl のパスの部分を使わないので、その操作にだけホストのみの `servers` を付けます（[Retrofit.Builder.baseUrl の説明](https://github.com/square/retrofit/blob/trunk/retrofit/src/main/java/retrofit2/Retrofit.java)）

## 制限事項（ビルドせずに解析するため）

- 型推論をしないので、`val x = foo()` のように型を書いていない変数や、ラムダの中の呼び出しの依存関係は、正しく取れないことがあります
- 同じ単純名のクラスが複数あるときは、`import` と同じパッケージから推定します。ワイルドカードの `import` が多いと、取り違えることがあります
- Gradle のスクリプトは実行しません。変数や関数で組み立てたフレーバー・`sourceSets`・`buildConfigField`、`buildSrc` やプラグインでの設定は読めません（読めなかった `sourceSets` は警告に出します）。そのときは `--src-dir` や `--exclude` で補ってください
- 画面遷移
  - クラスを変数やマップに入れて渡すもの（`val target = if (...) A::class.java else B::class.java` の先で遷移する、など）は、クラス名が書かれた画面から線を引きます。条件や実行時の値による分岐は区別しません
  - リフレクション（`Class.forName`）、ディープリンクの URL 文字列だけによる遷移、他のアプリへの遷移は検出しません
  - `FragmentTransaction` の `replace` / `add` と、単に Fragment を生成しただけのものは区別しません
- ER 図
  - Realm のマイグレーション（`RealmMigration`）の内容は反映しません。現在のモデルクラスだけを描きます
  - SQL は、実行時に組み立てる部分（ループや条件で作る文）を解決できません。解決できない部分は `{名前}` のまま残します
  - Room は対象外です
- API
  - Interceptor で付けるヘッダーや認証、エラー時のレスポンス、`@Url` の実際の URL は含みません
  - カスタムの Converter や TypeAdapter による変換は考慮しません
- Kotlin のコードに、文字列テンプレートの中の入れ子の `"` が多いなど、特殊な書き方があると、そのファイルの解析が崩れることがあります。解析に失敗したファイルは、警告に出して読み飛ばします

図は、コードを読むための手がかりです。最終的な判断は、ソースで確認してください。

## 開発

```sh
python3 -m unittest -v test_mermaid_diagrams.py
```

`testdata/sample/` はテスト用のダミーのプロジェクトです。2 つのフレーバーの次元と 3 つのビルドタイプ、`sourceSets` の変更、Shift_JIS のファイル、Realm（Java SDK と Kotlin SDK）、SQLite、Retrofit などを含みます。

同梱している mermaid.js を更新するときは、`vendor/mermaid.min.js` を差し替え、すべての図が描けることと、HTML がネットワークにアクセスしないことを確認してください。

## ファイル構成

- `mermaid_diagrams.py` — 解析・出力（`../android-common/android_variants.py` を読み込むので、`android-common/` と同じ階層に置いて実行してください）
- `template.html` — HTML のビューアー（`mermaid_diagrams.py` が図と mermaid.js を埋め込んで出力します）
- `vendor/mermaid.min.js` — [mermaid](https://github.com/mermaid-js/mermaid) 12.4.1（MIT License）。ライセンスは `vendor/mermaid-LICENSE`、同梱しているライブラリのライセンスは `vendor/mermaid-THIRD_PARTY_NOTICES` にあります
- `test_mermaid_diagrams.py` / `testdata/` — テスト
