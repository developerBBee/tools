# android-unused-resources

Android プロジェクトの未使用リソースを検出し、ブラウザでローカルに開ける単一 HTML のレポートを出力するツールです。CSV と JSON でも出力できます。

- **Python 3.8 以上の標準ライブラリだけ**で動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。出力される HTML も、外部 CDN やネット接続を使いません
- 対象プロジェクトのファイルは読むだけで、削除や書き換えはしません。削除は、レポートを見て開発者が行います
- ビルドせずに、ソースとリソースを直接解析します

## 使い方

```sh
python3 unused_resources.py /path/to/AndroidProject -o unused.html
open unused.html   # macOS の場合
```

| オプション | 説明 |
|---|---|
| `-o, --output` | 出力する HTML のパス（既定: `unused-resources.html`） |
| `--csv PATH` | 未使用の候補を CSV でも出力します。定義場所ごとに 1 行です（BOM 付き UTF-8） |
| `--csv-all` | CSV に、使用中・除外指定のリソースも含めます |
| `--json PATH` | すべてのリソースの判定結果を JSON でも出力します |
| `--keep GLOB` | 未使用と判定しないリソースを `種類/名前` の glob で指定します。複数指定できます（例: `--keep 'string/com_facebook_*'`） |
| `--exclude GLOB` | 除外するパスを、ルートからの相対パスの glob で指定します。複数指定できます（例: `--exclude 'legacy-module/*'`） |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q` | 進捗とサマリーの表示を抑制します |

## 判定のしかた

1. すべてのモジュール・ソースセットの `res/` から、リソースの宣言を集めます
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
4. たどり着けなかったリソースを、次のように分類します

| 状態 | 意味 |
|---|---|
| 未使用 | どこからも参照されていない |
| 未使用のリソースからのみ参照 | 参照しているのが未使用のリソースだけ。参照元と一緒に削除できる |
| テストからのみ参照 | テスト用のソースセット（`src/test*`、`src/androidTest*`）のコードやリソースからだけ参照されている |
| 動的参照の可能性 | `getIdentifier` で、名前の文字列から参照されている可能性がある（下記） |
| 除外指定 | `tools:ignore="UnusedResources"`、`tools:keep`、`--keep` で除外されている |
| 使用中 | 起点からたどり着ける |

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
| リソース一覧 | 状態・種類・名前・定義数・サイズ・参照元の数・定義場所。見出しをクリックすると並べ替えます |
| 種類別 | 種類ごとの全体の数・未使用の候補の数・割合・削除できるファイルのサイズ |
| モジュール別 | モジュールごとの同じ集計 |

- 上部の状態のカードをクリックすると、その状態の表示を切り替えます（「使用中」と「除外指定」は既定で非表示です）
- 「削除できるファイル」は、表示中の「未使用」と「未使用のリソースからのみ参照」のファイルサイズの合計です（values のリソースは 0 として数えます）
- 行をクリックすると、定義場所・参照元のリソース・参照先のリソース・テストや getIdentifier の箇所を表示します。参照元・参照先をクリックすると、そのリソースの詳細に移ります
- 「CSV」ボタンで、現在の絞り込み結果を書き出します
- `/` で検索欄へ移動し、`Esc` で詳細を閉じます

## 制限事項（ビルドせずに解析するため）

- **ライブラリのリソースを上書きしているもの**（ライブラリが自分の名前で参照するリソースを、アプリ側で同じ名前で定義しているもの）は、未使用と判定されます。`--keep` か `tools:keep` で除外してください
- **ライブラリモジュールを外部に公開している**場合、他のアプリから使われるリソースも未使用と判定されます
- `build.gradle` の `sourceSets` で `res.srcDirs` を変えている場合、`res` という名前以外のディレクトリは対象になりません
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

## ファイル構成

- `unused_resources.py` — 走査・判定・出力
- `template.html` — HTML レポート（`unused_resources.py` がデータを埋め込んで出力します）
- `test_unused_resources.py` / `testdata/` — テスト
