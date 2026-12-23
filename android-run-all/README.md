# android-run-all

このリポジトリの解析ツールを、1 つの Android プロジェクトに対して**まとめて実行**するツールです。結果は、このリポジトリの `output/` に、プロジェクト名と実行日時ごとにまとめて出力します。各レポートへのリンクをまとめた `index.html` と、最後に [`android-report`](../android-report/) で印刷・PDF 向けのレポート `report.html` も作ります。

- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。各ツールは、このリポジトリにあるスクリプトをそのまま子プロセスで実行します
- 対象プロジェクトのファイルは読むだけで、書き換えません

## 使い方

```sh
python3 android-run-all/run_all.py /path/to/AndroidProject
open output/AndroidProject/20261214-153012/index.html   # macOS の場合
```

ビルドフレーバーのあるプロジェクトでは、`--variant` を省略すると、解析するバリアントを一覧から選ぶように聞かれます（`mermaid` に渡します）。
`code-metrics`・`deprecation-scan`・`var-to-val`・`visibility`・`data-class`・`hardcoded`・`nonnull`・`gson-models`・`unused-resources`・`depgraph`・`ui-files`・`stale-tests`・`hotspots` は、`--variant` を明示したときだけそのバリアントを基準にし、省略したときはすべてのバリアントを合わせます。

```sh
python3 android-run-all/run_all.py /path/to/AndroidProject --list-variants        # バリアントの一覧
python3 android-run-all/run_all.py /path/to/AndroidProject --variant paidProdDebug  # 指定して実行
python3 android-run-all/run_all.py /path/to/AndroidProject -y                       # 聞かずに既定を使う
```

出力は次の構成になります。`output/` は git の管理外です（`.gitignore` に入っています）。

```
output/
  <プロジェクト名>/              … 既定はルートディレクトリ名（--name で変更）
    <実行日時>/                  … YYYYMMDD-HHMMSS（同じ秒に実行した場合は -2, -3 … を付けます）
      index.html                 … 各レポートへのリンクと、成功・失敗の一覧
      summary.json               … 実行したコマンド・終了コード・所要時間・出力ファイル
      report.html                … 印刷・PDF 向けのレポート（android-report。report.json・report-items.csv・report.log も）
      code-metrics/              … code-metrics.html, code-metrics.json, functions.csv, files.csv, run.log
      deprecation-scan/          … deprecation-report.html, deprecation.json, deprecation.csv, run.log
      var-to-val/                … var-to-val.html, var-to-val.json, var-to-val.csv, run.log
      visibility/                … visibility.html, visibility.json, visibility.csv, run.log
      data-class/                … data-class.html, data-class.json, data-class.csv, run.log
      hardcoded/                 … hardcoded.html, hardcoded.json, hardcoded.csv, run.log
      nonnull/                   … nonnull.html, nonnull.json, nonnull.csv, run.log
      gson-models/               … gson-models.html, gson-models.json, gson-models.csv, run.log
      unused-resources/          … unused-resources.html, unused-resources.json, unused-resources.csv, run.log
      depgraph/                  … depgraph.html, depgraph.json, run.log
      ui-files/                  … ui-files.html, ui-files.json, ui-files.csv, run.log
      mermaid/                   … diagrams.html, *.md, mmd/, openapi.yaml など, run.log
      stale-tests/               … stale-tests.html, stale-tests.json, stale-tests.csv, run.log
      codestyle/                 … codestyle.html, codestyle.json, codestyle.csv, run.log
      hotspots/                  … hotspots.html, hotspots.json, hotspots.csv, coupling.csv, run.log
      dev-speed/                 … dev-speed.html, dev-speed.json, dev-speed.csv, releases.csv, run.log
```

各ツールのターミナル出力（サマリーやエラー）は、それぞれの `run.log` に保存します。

### 実行するツールと順番

| ツール名 | 実行するスクリプト | メモ |
|---|---|---|
| `code-metrics` | `android-code-metrics/code_metrics.py` | 最初に実行し、JSON を `hotspots` の `--metrics` に渡します |
| `deprecation-scan` | `android-deprecation-scan/deprecation_scan.py` | |
| `var-to-val` | `android-var-to-val/var_to_val.py` | テスト用のソースセットの `var` は、既定で対象にしません（`--exclude-tests` は渡しません） |
| `visibility` | `android-visibility/visibility.py` | テスト用のソースセットの宣言は、既定で対象にしません（`--exclude-tests` は渡しません）。internal の提案は `--args 'visibility=--suggest-internal'` で指定します |
| `data-class` | `android-data-class/data_class.py` | テスト用のソースセットのクラスは、既定で対象にしません（`--exclude-tests` は渡しません）。候補にしないクラスは `--args 'data-class=--exclude-super BaseEntity'` などで足します |
| `hardcoded` | `android-hardcoded/hardcoded.py` | テスト用のソースセットは、既定で対象にしません（`--exclude-tests` は渡しません）。独自の関数は `--args 'hardcoded=--ui-call showBanner:1'` などで足します |
| `nonnull` | `android-nonnull/nonnull.py` | テスト用のソースセットの宣言は、既定で対象にしません（`--exclude-tests` は渡しません）。テストが null を渡すものは、検出から外します |
| `gson-models` | `android-gson-models/gson_models.py` | テスト用のソースセットは、既定で対象にしません（`--exclude-tests` は渡しません）。自動で見つからないラッパーは `--args "gson-models=--gson-call クラス名.関数名"` で指定します |
| `unused-resources` | `android-unused-resources/unused_resources.py` | |
| `depgraph` | `android-depgraph/depgraph.py` | |
| `ui-files` | `android-ui-files/ui_files.py` | |
| `mermaid` | `android-mermaid/mermaid_diagrams.py` | `--html` を付けて `diagrams.html` も出力します |
| `stale-tests` | `android-stale-tests/stale_tests.py` | |
| `codestyle` | `android-codestyle/codestyle.py` | `.idea/codeStyles` がない場合はスキップします。ソースを走査しないので `--exclude` は渡しません |
| `hotspots` | `android-hotspots/hotspots.py` | プロジェクトが git リポジトリの中にない場合はスキップします |
| `dev-speed` | `android-dev-speed/dev_speed.py` | 同上。今チェックアウトしているブランチを集計します。変えるときは `--args 'dev-speed=--branch develop'`。バリアントは区別しません |

`android-scaffold` と `placeholder-asset` は解析ツールではないため、実行しません。

### 印刷・PDF 向けのレポート

すべてのツールの実行が終わったら、`android-report/report.py` で、全体の要約・改善項目の一覧（決まった規則で優先度を付けたもの）・ホットスポットの上位をまとめた `report.html` を作り、`index.html` の先頭からリンクします。同じプロジェクトの前回の結果があれば、前回との増減も載せます（`--no-compare` を付けたときは比べません）。作らない場合は `--no-report` を付けてください。レポートの作成に失敗したときは `report.log` に詳細を残し、終了コードを 1 にします。内容と規則は [`android-report` の README](../android-report/README.md) を見てください。

### 結果を使った書き換え

run-all は解析だけを行い、対象のファイルは書き換えません。結果のうち確実に直せるもの（`var` → `val`、`private` にする）は、[`android-refactor`](../android-refactor/) に実行日時のディレクトリを渡して書き換えられます（既定は差分とプレビューだけを出し、`--apply` で書き込みます）。

### 前回の結果との比較

同じプロジェクト名の前回以前の実行結果があれば、いちばん新しいものの JSON を、次のツールの `--compare` に自動で渡します。改善の進み具合をレポートで確認できます。比較しない場合は `--no-compare` を付けてください。

- `code-metrics`: 前回の `code-metrics/code-metrics.json`
- `deprecation-scan`: 前回の `deprecation-scan/deprecation.json`
- `var-to-val`: 前回の `var-to-val/var-to-val.json`
- `visibility`: 前回の `visibility/visibility.json`
- `data-class`: 前回の `data-class/data-class.json`
- `hardcoded`: 前回の `hardcoded/hardcoded.json`
- `nonnull`: 前回の `nonnull/nonnull.json`
- `gson-models`: 前回の `gson-models/gson-models.json`

| オプション | 説明 |
|---|---|
| `--name NAME` | 出力に使うプロジェクト名（既定: ルートディレクトリ名）。ディレクトリ名に使えない文字は `_` に置き換えます |
| `--output-root DIR` | 出力ルート（既定: このリポジトリの `output/`） |
| `--only TOOL,...` | 実行するツールをカンマ区切りで指定します（例: `--only code-metrics,hotspots`） |
| `--skip TOOL,...` | 実行しないツールをカンマ区切りで指定します |
| `--exclude GLOB` | 除外するパスを、ルートからの相対パスの glob で指定します。`codestyle` 以外の全ツールに渡します。複数指定できます |
| `--exclude-tests` | テスト用のソースセットを除外します。対応するツール（`code-metrics`・`deprecation-scan`・`hotspots`）にだけ渡します |
| `--variant NAME` | 解析するビルドバリアント（例: `freeProdDebug`）。対応するツール（`mermaid`・`code-metrics`・`deprecation-scan`・`var-to-val`・`visibility`・`data-class`・`hardcoded`・`nonnull`・`gson-models`・`unused-resources`・`depgraph`・`ui-files`・`stale-tests`・`hotspots`）にだけ渡します。省略すると、対象プロジェクトの `build.gradle(.kts)` から見つけたバリアントを番号つきで表示し、選ばせます（Enter だけなら既定 = 最初の debug のバリアント）。選んだバリアントを渡すのは `mermaid` だけで、`code-metrics`・`deprecation-scan`・`var-to-val`・`visibility`・`data-class`・`hardcoded`・`nonnull`・`gson-models`・`unused-resources`・`depgraph`・`ui-files`・`stale-tests`・`hotspots` はすべてのバリアントを合わせます |
| `--list-variants` | 対象プロジェクトのバリアントをモジュールごとに表示して終了します |
| `-y, --yes` | 確認せずに進めます。`--variant` を省略したときは、一覧から選ばずに既定のバリアントを使います |
| `--title TITLE` | 各レポートに表示するタイトル（既定: 各ツールの既定 = ルートディレクトリ名） |
| `--args TOOL=ARGS` | 特定のツールに追加で渡す引数です。複数指定できます（例: `--args 'hotspots=--since all --anonymize-authors'`、`--args 'stale-tests=--git'`）。`--args` で `mermaid` に `--variant` を渡した場合は、バリアントの選択をしません |
| `--no-compare` | 前回の結果との比較をしません（レポートの前回との比較もしません） |
| `--no-report` | 印刷・PDF 向けのレポート（`report.html`）を作りません |
| `-n, --dry-run` | 実行するコマンドを表示するだけで、実行しません（何も書き込みません） |
| `--list-tools` | 実行できるツールの一覧を表示して終了します |
| `-q` | 進捗の表示を抑制します |

終了コードは、すべて成功（またはスキップ）なら 0、失敗したツールがあるかレポートの作成に失敗したら 1、引数の誤りなどで実行できなければ 2 です。1 つのツールが失敗しても、残りのツールは実行します。

## 制限事項

- 各ツールのオプションのうち、まとめて指定できるのは `--exclude`・`--exclude-tests`・`--title`・`--variant` だけです。それ以外は `--args` で個別に渡してください
- 前回の結果は、`output/<プロジェクト名>/` の中の実行日時の形（`YYYYMMDD-HHMMSS`）のディレクトリから探します。プロジェクト名（`--name`）を変えると、前回の結果として見つかりません
- バリアントの扱いはツールごとに違います。`index.html` の各ツールの「解析範囲」に表示します
  - `mermaid`: 1 つのバリアント（`--variant` か、一覧から選んだもの）
  - `unused-resources`: 既定はすべてのバリアントをそれぞれ判定して合わせる。`--variant` を明示したときはそのバリアントを基準にする
  - `code-metrics`: 既定はすべてのバリアントのファイルを数え、ビルド外のファイルは合計に含めない。一部のバリアントだけのファイルに印を付ける。`--variant` を明示したときはそのバリアントに入るファイルだけを数える（前回の結果と解析したバリアントが違うときは、比較の注意を表示する）
  - `deprecation-scan`: 既定はすべてのソースセットを検査し、一部のバリアントだけのファイルの検出に印を付ける。ビルド外の検出は件数に含めず分けて示す。`--variant` を明示したときはそのバリアントに入るファイルだけを検査する（前回の結果と解析したバリアントが違うときは、比較の注意を表示する）
  - `var-to-val`: 再代入は常にすべてのバリアントで探す。既定はすべての宣言を出し、一部のバリアントだけのファイルの宣言に印を付け、ビルド外の宣言は件数に含めず分けて示す。`--variant` を明示したときはそのバリアントに入るファイルの宣言だけを出す
  - `visibility`: 参照は常にすべてのバリアントで探す。既定はすべての宣言を出し、一部のバリアントだけのファイルの宣言に印を付け、ビルド外の宣言は件数に含めず分けて示す。`--variant` を明示したときはそのバリアントに入るファイルの宣言だけを出す
  - `data-class`: スーパークラスは常にすべてのバリアントでたどる。既定はすべてのクラスを出し、一部のバリアントだけのファイルのクラスに印を付け、ビルド外のクラスは件数に含めず分けて示す。`--variant` を明示したときはそのバリアントに入るファイルのクラスだけを出す
  - `hardcoded`: 既定はすべての検出を出し、一部のバリアントだけのファイルの検出に印を付け、ビルド外の検出は件数に含めず分けて示す。`--variant` を明示したときはそのバリアントに入るファイルだけを対象にする
  - `nonnull`: 入る値は常にすべてのバリアントで調べる。既定はすべての検出を出し、一部のバリアントだけのファイルの検出に印を付け、ビルド外の検出は件数に含めず分けて示す。`--variant` を明示したときはそのバリアントに入るファイルの検出だけを出す
  - `gson-models`: 使っている箇所は常にすべてのバリアントで探す。既定はすべてのクラスを出し、一部のバリアントだけのクラスに印を付け、ビルド外のクラスは件数に含めず分けて示す。`--variant` を明示したときはそのバリアントに入るファイルのクラスだけを出す
  - `depgraph`: 既定はすべてのバリアントを合わせ、同じ名前のクラスをソースセットごとに分け、一部のバリアントだけのクラス・ビルド外のクラスに印を付ける。循環はバリアントごとに判定する。`--variant` を明示したときはそのバリアントのソースセットだけで作る
  - `ui-files`: 既定はすべてのバリアントを合わせ、一部のバリアントだけのもの・ビルド外のものに印を付ける。`--variant` を明示したときはそのバリアントに入るものだけで作る
  - `stale-tests`: 既定はすべてのバリアントでテストを判定して合わせ、一部のバリアントだけで当てはまる指摘・ビルド外のテストに印を付ける。`--variant` を明示したときはそのバリアントでコンパイルされるテストだけを判定する
  - `hotspots`: 既定はすべてのソースセットのファイルを順位付けし、一部のバリアントだけのファイルに印を付け、ビルド外のファイルは順位の最後に回す。`--variant` を明示したときはそのバリアントに入るファイルだけで順位付けする（`code-metrics` にも同じバリアントが渡るので、`--metrics` の JSON とそろう）
- バリアントの一覧は `android-mermaid` の Gradle の解析（正規表現ベース）で作ります。端末から実行していないとき（パイプ・CI など）は一覧から選ばず、既定のバリアントを使います
- 古い実行結果は自動では消しません。不要になったら `output/` の中を手で削除してください
- 各ツールの解析の限界は、それぞれの README の「制限事項」を見てください

## ファイル構成

| ファイル | 内容 |
|---|---|
| `run_all.py` | 本体 |
| `test_run_all.py` | テスト（`python3 test_run_all.py`。`android-hotspots/testdata/make_sample_repo.py` でダミーの git リポジトリを作って全ツールを実行します） |
