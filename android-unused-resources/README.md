# android-unused-resources

Android プロジェクトの未使用リソースを検出し、ブラウザでローカルに開ける単一 HTML のレポートを出力するツールです。CSV と JSON でも出力できます。

- **Python 3.8 以上の標準ライブラリだけ**で動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。出力される HTML も、外部 CDN やネット接続を使いません
- 対象プロジェクトのファイルは読むだけで、削除や書き換えはしません。削除は、レポートを見て開発者が行います
- ビルドせずに、ソースとリソースを直接解析します
- **ビルドバリアントごとに判定してから合わせます**。どのバリアントでも使われないものだけを「未使用」にし、一部のバリアントでだけ使われるもの（debug のみ、free のみなど）は、そのバリアントを表示します

## 使い方

```sh
python3 unused_resources.py /path/to/AndroidProject -o unused.html
open unused.html   # macOS の場合

python3 unused_resources.py /path/to/AndroidProject --list-variants              # バリアントの一覧
python3 unused_resources.py /path/to/AndroidProject --variant freeProdRelease    # release で使われているかを基準にする
```

`android-common/`（共通モジュール）を読み込むので、このリポジトリと同じく `android-common/` と同じ階層に置いて実行してください。

| オプション | 説明 |
|---|---|
| `-o, --output` | 出力する HTML のパス（既定: `unused-resources.html`） |
| `--csv PATH` | 未使用の候補を CSV でも出力します。定義場所ごとに 1 行です（BOM 付き UTF-8） |
| `--csv-all` | CSV に、使用中・除外指定のリソースも含めます |
| `--json PATH` | すべてのリソースの判定結果を JSON でも出力します |
| `--keep GLOB` | 未使用と判定しないリソースを `種類/名前` の glob で指定します。複数指定できます（例: `--keep 'string/com_facebook_*'`） |
| `--exclude GLOB` | 除外するパスを、ルートからの相対パスの glob で指定します。複数指定できます（例: `--exclude 'legacy-module/*'`） |
| `--variant NAME` | このバリアントで使われているかを基準に判定します（例: `freeProdRelease`）。ほかのバリアントでだけ使われているものは「ほかのバリアントで使用」になり、「未使用」にはなりません。省略すると、すべてのバリアントを判定して合わせます |
| `--list-variants` | 見つかったバリアントを表示して終了します。`--variant` に指定できるのは「アプリ」の行のバリアントです |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q` | 進捗とサマリーの表示を抑制します |

## 判定のしかた

1. すべてのモジュール・ソースセットの `res/` から、リソースの宣言を集めます。宣言ごとに、どのモジュールのどのソースセットにあるかを記録します
   - ファイルのリソース: `drawable` `mipmap` `layout` `menu` `xml` `raw` `anim` `animator` `color` `font` `navigation` `transition` `interpolator`
   - values のリソース: `string` `plurals` `array`（string-array / integer-array）`color` `dimen` `style` `integer` `bool` `fraction`、`<item type="...">`
   - 同じ種類・名前のリソースは、修飾子（`values-ja`、`drawable-hdpi` など）やソースセット（`debug` など）が違っても 1 つとして扱い、定義場所をすべて表示します
2. 次の場所からの参照を「起点」にします
   - Kotlin / Java の `R.type.name`（`com.example.R.string.x` のような完全修飾名や `import ...R as AppR` の別名も含みます。`android.R` は対象外です）
   - ViewBinding / DataBinding のクラス名（`ActivityMainBinding` → `activity_main.xml`、`<data class="...">` での名前の変更にも対応します）
   - Kotlin synthetics の import（`kotlinx.android.synthetic.main.activity_main.*`）
   - `AndroidManifest.xml` と Gradle ファイル（`manifestPlaceholders` など）の `@type/name`
3. 起点から、リソース同士の参照をたどります
   - XML の `@type/name`（属性・テキスト・`@{...}` のデータバインディング式の中も含みます）
   - style の親（`parent="..."`、および `Theme.App.Dark` → `Theme.App` のような名前による暗黙の親）
4. 2・3 を**ビルドバリアントごとに**行います（下記）
5. どのバリアントでもたどり着けなかったリソースを、次のように分類します

| 状態 | 意味 |
|---|---|
| 未使用 | どのバリアントでも、どこからも参照されていない |
| 使われない定義からのみ参照 | 参照しているのが、未使用のリソースか、フレーバーなどで上書きされて使われない定義だけ。参照元と一緒に削除できる |
| ビルド外からのみ参照 | どのバリアントのソースセットにも含まれない場所（下記）からだけ参照されている。その場所がビルドに含まれないことを確かめてから削除する |
| テストからのみ参照 | テスト用のソースセット（`test`・`testFree`・`androidTest`・`androidTestDebug`・`testFixtures` など）のコードやリソースからだけ参照されている |
| 動的参照の可能性 | `getIdentifier` で、名前の文字列から参照されている可能性がある（下記） |
| ほかのバリアントで使用 | `--variant`（または HTML で選んだバリアント）では使われていないが、ほかのバリアントで使われている。削除しない |
| 除外指定 | `tools:ignore="UnusedResources"`、`tools:keep`、`--keep` で除外されている |
| 使用中 | 起点からたどり着ける（`--variant` を指定したときは、そのバリアントで） |

### ビルドバリアント

`build.gradle(.kts)` のフレーバー・ビルドタイプ・`sourceSets` を読み（[android-common](../android-common/README.md)）、アプリのモジュールのバリアント（`freeProdDebug` など）ごとに、次のように判定します。

- **起点**は、そのバリアントに含まれるソースセット（`main`、`free`、`prod`、`freeProd`、`debug`、`freeProdDebug`、`sourceSets` で追加したディレクトリ）のファイルだけです。ライブラリのモジュールは、アプリのバリアントに対応するバリアント（`matchingFallbacks`・`missingDimensionStrategy` も考慮します）のソースセットを使います
- **上書き**: 同じモジュールに同じ種類・名前・修飾子のリソースが複数のソースセットにあるときは、優先度の高いもの（バリアント ＞ ビルドタイプ ＞ フレーバーの組み合わせ ＞ フレーバー ＞ `main`）だけが有効です。上書きされた定義の中の参照は数えません。どのバリアントでも上書きされている定義は、定義場所に「上書きされて使われない定義」と表示します
- **テスト**は、そのバリアントのテスト用ソースセット（`test`、`testFree`、`testFreeProdDebug` など。`androidTest` は `testBuildType`（既定 debug）のバリアントだけ）を使います
- 各バリアントの結果を合わせ、どのバリアントでも使われないものだけを「未使用」などにします。一部のバリアントでだけ使われているものは「使用中」のまま、名前の下に「debug のみ」「free × dev × debug のみ」のように表示します

**どのバリアントにも含まれない場所**: `src/old/` のようにどのソースセットにも当てはまらないディレクトリ、`src/devRelease/` のように Android Gradle プラグインが作らない名前の組み合わせ、アプリが使わないライブラリのフレーバー（`missingDimensionStrategy` で選ばれないもの）など。ここにある定義は「どのバリアントにも含まれない場所の定義」と表示し、ここからの参照だけで使われているリソースは「ビルド外からのみ参照」にします（使用中にも未使用にもしません）。場所の一覧は警告に表示します。

バリアントを読み取れないとき（Gradle のファイルがないなど）は、登録されているソースセットをすべてまとめて 1 つとして判定します。

コメントの中の参照は数えません。Kotlin / Java では、文字列リテラルの中の `R.string.x` も数えません。

### 動的参照（getIdentifier）

コードに `getIdentifier(` があるときだけ、コード中の文字列リテラルと名前を照合し、次のリソースを「動的参照の可能性」にします。

- 文字列と名前が完全に一致するもの（`"banner_top"` → `banner_top`）
- `_` で終わる文字列か、Kotlin の文字列テンプレート（`"flag_$lang"`）の前半で始まるもの（`"flag_"` → `flag_ja`、`flag_en`）。前半が 3 文字以上のときだけ照合します

削除する前に、詳細パネルに表示される `getIdentifier` の呼び出し箇所を確認してください。

### 除外の指定

意図的に残すリソースは、Android Lint と同じ書き方で除外できます。

```xml
<!-- values の要素 -->
<string name="promo_title" tools:ignore="UnusedResources">…</string>

<!-- ファイルのリソースは、ルート要素に書きます。values ファイルの <resources> に書くと、そのファイル全体が対象です -->
<vector xmlns:tools="http://schemas.android.com/tools" tools:ignore="UnusedResources" … />

<!-- res/raw/keep.xml などの tools:keep（* を使えます） -->
<resources xmlns:tools="http://schemas.android.com/tools"
    tools:keep="@drawable/promo_*,@string/promo_title" />
```

除外したリソースが参照しているリソースは、使用中として扱います。

## HTML レポートの操作

| タブ | 内容 |
|---|---|
| リソース一覧 | 状態・種類・名前（一部のバリアントでだけ使われるものは、そのバリアント）・定義数・サイズ・参照元の数・定義場所。見出しをクリックすると並べ替えます |
| 種類別 | 種類ごとの全体の数・未使用の候補の数・割合・削除できるファイルのサイズ |
| モジュール別 | モジュールごとの同じ集計 |

- 左の「ビルドバリアント」で 1 つのバリアントを選ぶと、そのバリアントで使われているかで表示し直します（`--variant` と同じ判定です）。たとえば release のバリアントを選び、「ほかのバリアントで使用」を表示すると、debug でだけ使われているリソースを確認できます
- 上部の状態のカードをクリックすると、その状態の表示を切り替えます（「使用中」「ほかのバリアントで使用」「除外指定」は既定で非表示です）
- 「削除できるファイル」は、表示中の「未使用」と「使われない定義からのみ参照」のファイルサイズの合計です（values のリソースは 0 として数えます）
- 詳細の定義場所には、ソースセット名と、「上書きされて使われない定義」「どのバリアントにも含まれない場所の定義」の注記を表示します
- 行をクリックすると、定義場所・参照元のリソース・参照先のリソース・テストや getIdentifier の箇所を表示します。参照元・参照先をクリックすると、そのリソースの詳細に移ります
- 「CSV」ボタンで、現在の絞り込み結果を書き出します
- `/` で検索欄へ移動し、`Esc` で詳細を閉じます

## 制限事項（ビルドせずに解析するため）

- **ライブラリのリソースを上書きしているもの**（ライブラリが自分の名前で参照するリソースを、アプリ側で同じ名前で定義しているもの）は、未使用と判定されます。`--keep` か `tools:keep` で除外してください
- **ライブラリモジュールを外部に公開している**場合、他のアプリから使われるリソースも未使用と判定されます
- `build.gradle` の `sourceSets` で `res.srcDirs` を変えている場合、`res` という名前以外のディレクトリは対象になりません（`flavors/paid/res` のように `res` という名前のディレクトリは対象です）
- Gradle のスクリプトは実行せず文字列として読みます。`buildSrc`・`build-logic` のプラグインの中で定義したフレーバーやソースセットは読めないため、そのディレクトリは「どのバリアントにも含まれない場所」になります（未使用にはせず「ビルド外からのみ参照」に分けます）。`variantFilter` で無効にしたバリアントも判定に含めます
- 上書きは同じモジュールの中だけで判定します。アプリのリソースがライブラリの同じ名前のリソースを上書きする場合は、どちらも有効として扱います（未使用の判定は控えめになります）
- 「テストからのみ参照」「動的参照の可能性」は、どれかのバリアントで当てはまるかで判定します（`--variant` を指定しても、そのバリアントに限りません）
- Gradle の `resValue` で生成されるリソースは対象外です
- 同じ名前のリソースはモジュールをまたいで 1 つとして扱います（`nonTransitiveRClass` の設定は考慮しません。参照を広めに数えるので、未使用の判定は控えめになります）
- `id` / `attr` / `styleable` は対象外です
- リフレクションなど、`getIdentifier` 以外の方法で名前から参照しているものは検出できません

最終的に削除するかは、ビルドと動作確認で判断してください。削除後に Android Lint の `UnusedResources` で確認するのもおすすめです。

## 開発

```sh
python3 -m unittest -v test_unused_resources.py
```

`testdata/sample/` はテスト用のダミーのプロジェクトです。各リソースの期待する判定結果を `testdata/sample/expected.json` に書いていて、実際の判定と完全に一致することを確かめます。判定のしかたを変えたときは、サンプルと期待値も更新してください。

ビルドバリアントの扱いは、共通のサンプル `../android-common/testdata/variant-sample/`（ケースの一覧は `CASES.md`）に対する期待結果 `testdata/variant-expected.json`（状態と使われるバリアント）で確かめます。

## ファイル構成

- `unused_resources.py` — 走査・判定・出力
- `template.html` — HTML レポート（`unused_resources.py` がデータを埋め込んで出力します）
- `test_unused_resources.py` / `testdata/` — テスト（`testdata/variant-expected.json` は `android-common/testdata/variant-sample` の期待結果）
