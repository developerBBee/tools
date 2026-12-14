# android-codestyle

Android Studio / IntelliJ IDEA のプロジェクトのコードスタイル設定（`.idea/codeStyles/Project.xml` と `codeStyleConfig.xml`）を解析して、設定されている内容を日本語の説明つきで表示するツールです。ブラウザでローカルに開ける単一 HTML に出力します。ターミナルへのテキスト表示や、CSV / JSON での出力もできます。

- **Python 3.8 以上の標準ライブラリだけ**で動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。出力される HTML も、外部 CDN やネット接続を使いません
- 対象プロジェクトのファイルは読むだけで、書き換えません

## 使い方

```sh
python3 codestyle.py /path/to/AndroidProject -o codestyle.html
open codestyle.html   # macOS の場合

# ターミナルに全体を表示するだけの場合
python3 codestyle.py /path/to/AndroidProject --text --no-html
```

引数には、プロジェクトのルート・`.idea`・`.idea/codeStyles`・`Project.xml` のどれを渡してもかまいません。IDE から書き出したスキームの XML（`<code_scheme>` がルートのもの）も読めます。

| オプション | 説明 |
|---|---|
| `target` | プロジェクトのルート、`.idea`、`.idea/codeStyles`、または `Project.xml` のパス（既定: カレントディレクトリ） |
| `-o, --output` | 出力する HTML のパス（既定: `codestyle.html`） |
| `--csv PATH` | 設定の一覧を CSV でも出力します。1 項目 1 行です（BOM 付き UTF-8） |
| `--json PATH` | 解析結果を JSON でも出力します |
| `--text` | 設定の全体をテキストで標準出力に表示します |
| `--no-html` | HTML を出力しません |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q` | サマリーの表示を抑制します |

## 表示する内容

| HTML のタブ | 内容 |
|---|---|
| 概要 | 使われる設定（Project.xml か IDE のスキームか）、右マージン、改行コード、言語ごとの主な設定（インデント・継続インデント・タブ・右マージン）、import の設定（ワイルドカード import の条件・並び順）、`codeStyleConfig.xml` の内容 |
| 設定一覧 | すべての設定を、言語（全般 / Kotlin / Java / XML …）とグループ（固有設定・共通の設定・インデント）ごとに表示します。設定名・説明・値で絞り込めます |
| 並び替えルール | 「コードの並び替え」のルール（arrangement）を、上から順に読める式で表示します。Android の XML 属性の並び順などです |
| EditorConfig | ルートに `.editorconfig` がある場合、その内容です |
| 元の XML | `Project.xml` の中身そのものです |

### 値の読み替え

数値などで保存されている値は、IDE の設定画面での意味に読み替えて、元の値を括弧で添えます。

| 設定 | 例 |
|---|---|
| 折り返し（`〜_WRAP` など） | `0` 折り返さない / `1` 長い場合は折り返す / `2` 常に折り返す / `5` 長い場合は 1 項目ずつ折り返す |
| 波括弧の位置（`〜BRACE_STYLE`） | `1` 同じ行の末尾 / `2` 次の行 / `3` 次の行（字下げする） / `5` 折り返した場合は次の行 |
| 波括弧の強制（`〜_BRACE_FORCE`） | `0` 強制しない / `1` 複数行の場合は付ける / `3` 常に付ける |
| `FORCE_REARRANGE_MODE` | `0` ダイアログの指定に従う / `1` 常に並び替える / `2` 並び替えない |
| `LINE_SEPARATOR` | LF / CRLF / CR |
| ワイルドカード import の数 | `2147483647` は「ワイルドカード import にしない」 |
| `true` / `false` | はい / いいえ |
| import のパッケージ | `java.util.*（サブパッケージを含む）`、`その他すべての import`、`static その他すべての import`、`別名つきの import`、空行 |

このツールに説明がない設定も、設定名と値はそのまま表示します（HTML では「説明のある項目だけ」で隠せます）。

### どの設定が使われるか

- `codeStyleConfig.xml` の `USE_PER_PROJECT_SETTINGS` が `true` のときだけ、`Project.xml` が使われます。`false` または項目がない場合は、IDE のスキーム（`PREFERRED_PROJECT_CODE_STYLE`、なければ Default）が使われるので、警告を出します
- `Project.xml` には、IDE の既定値から変えた項目だけが保存されます。表示されない項目は既定値のままです
- `.editorconfig` があり、IDE の EditorConfig サポートが有効な場合は、`.editorconfig` の設定が優先されます

## 制限事項

- IDE の既定値は持っていません。保存されていない項目の値（既定値）は表示しません
- 設定の説明は、よく使う設定についてだけ持っています。IDE のバージョンやプラグインによる新しい設定は、説明なしで表示します
- 値の読み替えは設定名の規則（`〜_WRAP` など）で行っています。同じ規則の名前で意味の違う設定があると、読み替えが正しくないことがあります（元の値も常に表示します）
- 並び替えルールは、条件をそのまま式にして表示します。IDE の画面の表現とは異なります
- `.editorconfig` はルートにあるものだけを読み、内容を表示するだけです。`Project.xml` との食い違いは判定しません
- IDE 側（`~/Library/Application Support/Google/AndroidStudio*/codestyles` など）のスキームは読みません。必要なら、そのファイルを引数に渡してください

## 開発

```sh
python3 -m unittest -v test_codestyle.py
```

`testdata/sample/` はテスト用のダミーのプロジェクトです（`.idea/codeStyles/` と `.editorconfig` だけを置いています）。

## ファイル構成

- `codestyle.py` — 解析・出力
- `template.html` — HTML レポート（`codestyle.py` がデータを埋め込んで出力します）
- `test_codestyle.py` / `testdata/` — テスト
