# android-ui-files

Android プロジェクト（View と XML レイアウトで作られた画面）の UI ファイルを一覧化するツールです。Activity・Fragment・View などのクラスとレイアウトファイルの関係を、ブラウザでローカルに開ける単一 HTML に出力します。CSV と JSON でも出力できます。

- **Python 3.8 以上の標準ライブラリだけ**で動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。出力される HTML も、外部 CDN やネット接続を使いません
- 対象プロジェクトのファイルは読むだけで、書き換えません
- ビルドせずに、ソースとレイアウトを直接解析します
- ビルドバリアント（フレーバー × ビルドタイプ）を考慮します。フレーバーごとにある同じ名前のクラスを別々に残し、一部のバリアントだけに入るもの・どのバリアントにも入らない場所（ビルド外）のものに印を付けます。`--variant` で 1 つのバリアントに絞れます
- **`android-common/` を同じ階層に置いてください**（Gradle とソースセットの解析に `android-common/android_variants.py` を使います）。このディレクトリだけをコピーすると動きません

## 使い方

```sh
python3 ui_files.py /path/to/AndroidProject -o ui-files.html
open ui-files.html   # macOS の場合

# 1 つのビルドバリアントに入るものだけで作る
python3 ui_files.py /path/to/AndroidProject --variant paidProdRelease
python3 ui_files.py /path/to/AndroidProject --list-variants   # バリアントの一覧
```

| オプション | 説明 |
|---|---|
| `-o, --output` | 出力する HTML のパス（既定: `ui-files.html`） |
| `--csv PATH` | 一覧を CSV でも出力します。クラスとレイアウトが 1 行ずつです（BOM 付き UTF-8） |
| `--json PATH` | 解析結果（クラス・レイアウト・関連付け）を JSON でも出力します |
| `--keyword WORD` | 画面名として拾う語です（既定: `画面`）。複数指定できます。指定すると既定の `画面` は使われないので、両方使う場合は `--keyword 画面 --keyword ダイアログ` のように指定します |
| `--exclude GLOB` | 除外するパスを、ルートからの相対パスの glob で指定します。複数指定できます（例: `--exclude 'legacy-module/*'`） |
| `--variant NAME` | このビルドバリアント（例: `freeProdDebug`）に入るクラス・レイアウト・関連付けだけで、ツリーと一覧を作ります。アプリのモジュールのバリアント名だけを受け付けます（見つからなければ終了コード 2）。指定しない場合は、すべてのバリアントを合わせて表示します |
| `--list-variants` | ビルドバリアントの一覧（アプリ・ライブラリのモジュールごと）を表示して終了します |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q` | 進捗とサマリーの表示を抑制します |

## HTML レポート

| タブ | 内容 |
|---|---|
| 画面ツリー | Activity を根にして、レイアウト → include したレイアウト・Fragment・カスタム View → その Fragment のレイアウト …… とたどったツリーです。ランチャーの Activity を先頭に表示します。Activity からたどり着けないクラスは「Activity から到達しないもの」にまとめます。「レイアウトを表示」をオフにすると、クラスだけのツリー（Activity → Fragment → View）になります |
| クラス一覧 | クラスごとに、種類・画面名・使っているレイアウト・コードで生成している子のクラス・使われている場所を表示します。クラスのコメントに画面名がない場合は、レイアウトのコメントの画面名を点線の枠で表示します |
| レイアウト一覧 | レイアウトごとに、画面名・使っているクラス（プロジェクト外のクラスは灰色）・含むレイアウト・使われている場所を表示します |
| 未関連付け | レイアウトが見つからない Activity / Fragment / Dialog、どこからも使われていないレイアウト、Activity から到達しないクラスです |

名前をクリックすると、右側に詳細（完全修飾名、ファイルと行、ソースセット、含まれるバリアント、継承、画面名のコメント全文、関連付けの根拠とその場所）を表示します。検索欄では、クラス名・画面名・ファイル名・ソースセット名で絞り込めます。

左の「ビルドバリアント」でバリアントを選ぶと、そのバリアントに入るものだけで、ツリー・一覧・件数・未関連付けを作り直します（`--variant` を指定したときと同じ結果です）。「すべてのバリアント」では、次の印を付けます。

| 印 | 意味 |
|---|---|
| <code>paid のみ</code>（青緑） | 一部のバリアントだけに入るクラス・レイアウト・関連付け。`free × debug のみ` のように、フレーバーとビルドタイプで表せるときはその形で、表せないときはバリアント名を並べます |
| <code>ビルド外</code>（黄） | どのバリアントにも入らない場所（登録されていない `src/old` など）のクラスと、そこからの関連付け。ツリーでは「ビルド外」の欄にまとめます |
| <code>上書きされて使われない</code>（黄） | レイアウトのファイルのうち、すべてのバリアントで、優先度の高いソースセットの同じ名前のファイルに上書きされるもの |
| <code>free</code>（灰） | クラスのソースセット（`main` 以外で、バリアントの印と同じことを言わないとき） |

## 解析のしかた

### 対象のクラスと種類

Kotlin / Java のクラスを、継承をたどって次の種類に分けます。プロジェクト内の基底クラス（`BaseFragment` など）を経由していてもたどります。プロジェクト外のクラスは、名前で判断します（`〜Activity`、`〜Fragment`、`〜Adapter`、`〜ViewHolder`、`〜Dialog`、`View` / `〜Layout` / `〜View` / `〜Button` など）。

| 種類 | 例 |
|---|---|
| Activity | `AppCompatActivity` などを継承したクラス。`AndroidManifest.xml` に `<activity>` として宣言されたクラス |
| Fragment | `Fragment`、`DialogFragment`、`BottomSheetDialogFragment`、`PreferenceFragmentCompat` など |
| Dialog | `Dialog`、`AlertDialog`、`BottomSheetDialog` など |
| View | `View` や `FrameLayout` などを継承したカスタム View。レイアウトにタグとして書かれているクラス |
| Adapter | `RecyclerView.Adapter`、`ArrayAdapter`、`FragmentStateAdapter` など |
| ViewHolder | `RecyclerView.ViewHolder` など |
| その他 | 上のどれでもないが、レイアウトを使っているクラス（`R.layout.x` や `XxxBinding` を参照しているもの） |

テスト用のソースセット（`src/test*`、`src/androidTest*`）と、`src` の外の `build` などのディレクトリは対象外です。Kotlin の `companion object` は、外側のクラスの一部として扱います。

### 関連付けの根拠

ツリーや一覧には、関連付けの根拠をラベルで表示します。

| 根拠 | 読み取る書き方 |
|---|---|
| `setContentView` | `setContentView(R.layout.x)` |
| `コンストラクタ` | `class F : Fragment(R.layout.x)`、`super(R.layout.x)` |
| `ViewBinding` | `XxxBinding`（`activity_main.xml` → `ActivityMainBinding`）を参照している |
| `DataBinding` | `DataBindingUtil.setContentView(this, R.layout.x)` など。`<layout>` のレイアウトの `XxxBinding`、`<data class="...">` で変えた名前も含みます |
| `synthetics` | `import kotlinx.android.synthetic.main.x.*` |
| `inflate` | `inflater.inflate(R.layout.x, ...)`、`View.inflate(context, R.layout.x, this)` |
| `R.layout` | 上のどれでもない `R.layout.x` の参照（`AlertDialog.Builder.setView(R.layout.x)` など） |
| `tools:context` | レイアウトのルート要素などの `tools:context=".MainActivity"` |
| `include` ほか | レイアウトの `<include layout="@layout/x">`。`@layout/x` を値に持つほかの属性（`ViewStub` の `android:layout`、`tools:listitem`、`app:headerLayout` など）は属性名を表示します |
| `<fragment>` / `FragmentContainerView` | `android:name`（または `class`）に書かれた Fragment |
| `<view>` / `カスタム View` | `<view class="...">`、`<com.example.HeaderView>` のようなタグ |
| `コード` | クラスの中で、ほかの UI クラスを生成・参照している（`HomeFragment()`、`HomeFragment.newInstance()`、`new LoadingDialog(this)`、`UserAdapter(...)`、`DetailFragment::class` など） |

`コード` の関連付けは、Fragment・Dialog・View・Adapter・ViewHolder・その他への参照だけです。Activity への参照（`Intent(this, DetailActivity::class.java)` など）は画面遷移とみなして、関連付けません。Fragment から Fragment への `replace` のように、画面遷移でも関連付けられるものがあります。

コメントと文字列リテラルの中の参照は数えません。

### ビルドバリアント

`build.gradle` / `build.gradle.kts` からフレーバー・ビルドタイプ・`sourceSets` を読み（`android-common/android_variants.py`）、ファイルごとに、どのモジュールのどのソースセットに属するかと、どのバリアントに入るかを求めます。

- **ソースセット**: `src/<名前>/` の名前ではなく、Gradle の設定から決めます。`sourceSets` で追加したディレクトリ（`flavors/paid/java` など）も、そのソースセットとして扱います。テスト用のソースセット（`test`・`androidTest`・`testFixtures` で始まり、次が大文字のもの）は対象外です。`latest` のような名前のフレーバーはテストとみなしません
- **同じ完全修飾名のクラス**: `src/free` と `src/paid` の `SettingsActivity` のように、ソースセットごとに同じクラスがある場合は、別々のクラスとして残します（ID は `c:com.example.SettingsActivity@free` のようにソースセット名を付けます）
- **関連付け**: 関連付けは、両方が同時に存在するバリアントだけで成り立つものとします。たとえば free のレイアウトの `tools:context=".SettingsActivity"` は、free の `SettingsActivity` だけにつなぎます。関連付けのもとが一部のバリアントだけにある場合は、その関連付けも同じバリアントだけに付けます
- **レイアウトの上書き**: 同じモジュールの同じ名前・同じ修飾子のレイアウトは、バリアントごとに、優先度の一番高いソースセット（バリアント > ビルドタイプ > フレーバー > main）のファイルだけが使われるとみなします。上書きされるファイルからの関連付け（`<include>` など）は、そのファイルが使われるバリアントだけに付けます
- **ライブラリのモジュール**: アプリのバリアントに合わせて、`matchingFallbacks`・`missingDimensionStrategy` でライブラリのフレーバーとビルドタイプを決めます。アプリが選ばないライブラリのフレーバー（`missingDimensionStrategy` で選ばれない `amazon` など）は「ビルド外」です
- **Activity から到達**: バリアントごとに、そのバリアントの Activity から、そのバリアントの関連付けだけをたどって判定します。一部のバリアントだけで到達するものは、CSV の「Activity から到達」に `はい（free のみ）` のように書きます
- Gradle を読み取れない場合（`build.gradle` がないなど）は、すべての場所のファイルを 1 つにまとめて解析し、警告を出します

参考（公式ドキュメント）: [ビルド バリアントを設定する](https://developer.android.com/build/build-variants)（ソースセットと優先順位）、[ビルド依存関係を追加する](https://developer.android.com/build/dependencies)（`matchingFallbacks`・`missingDimensionStrategy`）、[アプリリソースを追加する](https://developer.android.com/studio/write/add-resources)（リソースの上書き）

### 画面名（「〇〇画面」のコメント）

次の場所のコメントから、`画面`（`--keyword` で変更可）で終わる語句を取り出して、画面名として表示します。コメントの全文は詳細とツールチップで見られます。

- **Kotlin / Java**: `{ }` の外にあるコメント。ファイルの先頭、`package` や `import` の前後、クラス宣言の直前（KDoc / Javadoc / 行コメント）、クラスのヘッダーの中です。次に宣言されているトップレベルのクラスに割り当てます（後ろにクラスがない場合は直前のクラス）
- **レイアウト**: ルート要素の外にあるコメント（`<?xml ...?>` とルート要素の間、ルート要素の後ろ）。データバインディングの `<layout>` の場合は、その直下（`<data>` や View のルート要素の外）も対象です

次のコメントは、**遷移先の画面を書いている可能性があるので拾いません**。

- クラス・関数・トップレベル関数などの `{ }` の中のコメント（入れ子のクラスの宣言の前も含みます）
- レイアウトのルート要素の中、`<data>` の中のコメント

語句の取り出し方:

- 「ログイン画面」「【設定画面】」「ユーザー詳細を表示する画面です」→「ログイン画面」「設定画面」「ユーザー詳細を表示する画面」
- 「ログイン画面とホーム画面」→「ログイン画面」「ホーム画面」
- `画面` の直後に漢字・カタカナ・英数字が続くもの（「画面遷移」「画面サイズ」「画面ID」）は、画面名とみなしません
- `画面` の直前に空白や記号がある場合（「TODO 画面回転」「画面: ログイン」）は拾いません

## 制限事項（ビルドせずに解析するため）

- 正規表現と簡易的な構文解析で読んでいます。Kotlin / Java の文法を完全には解釈しないため、珍しい書き方は読み落とすことがあります
- クラス名の解決は、import・同じパッケージ・プロジェクト内で一意な単純名の順に行います。同じ単純名のクラスが複数あり import で区別できない場合は、関連付けないことがあります
- 基底クラスでレイアウトを決めている場合（`abstract val layoutId` を子クラスで `R.layout.x` にするなど）は、子クラスに `R.layout.x` があれば関連付けますが、基底クラスのジェネリクスや抽象メソッドから推論はしません
- `R.layout.x` を変数に入れてから別のクラスに渡している場合は、`R.layout.x` を書いたクラスに関連付けます
- Navigation のグラフ（`res/navigation/*.xml`）は解析しません。`NavHostFragment` で表示する Fragment は「Activity から到達しないもの」に出ることがあります
- リフレクションや、文字列からクラスを作るもの（`Class.forName` など）は追えません
- Jetpack Compose の画面は対象外です（`@Composable` は解析しません）
- `build.gradle` の `sourceSets` で `res.srcDirs` を変えている場合、`res` という名前以外のディレクトリのレイアウトは対象になりません
- 同じ名前のレイアウトは、モジュールをまたいでも 1 つとして扱います。上書きの判定はモジュールの中だけで行い、アプリのレイアウトがライブラリの同じ名前のレイアウトを上書きすることは考えません
- Gradle は正規表現で読んでいます。`buildSrc`・`build-logic`（Convention Plugin）で定義したフレーバーや、`variantFilter` / `beforeVariants` で除いたバリアントは読み取れません。読み取れないフレーバーのソースセットは「ビルド外」になることがあります
- 同じ完全修飾名のクラスの継承は、名前の解決で選んだ 1 つ（代表）の親をたどって種類を決めます
- XML として読めないレイアウトは、簡易解析に切り替えて警告を出します

## 開発

```sh
python3 -m unittest -v test_ui_files.py
```

`testdata/sample/` はテスト用のダミーのプロジェクトです。ビルドバリアントの扱いは、共通の検証用サンプル `../android-common/testdata/variant-sample/`（ケースは `CASES.md`）を解析し、`testdata/variant-expected.json` と一致することを確かめます。クラスの種類・画面名・関連付けの期待値を `testdata/sample/expected.json` に書いていて、実際の解析結果と完全に一致することを確かめます。解析のしかたを変えたときは、サンプルと期待値も更新してください。

## ファイル構成

- `ui_files.py` — 走査・解析・出力
- `template.html` — HTML レポート（`ui_files.py` がデータを埋め込んで出力します）
- `test_ui_files.py` / `testdata/` — テスト（`testdata/variant-expected.json` は variant-sample の期待結果）
- `../android-common/android_variants.py` — Gradle・ソースセット・バリアントの解析（共通モジュール）
