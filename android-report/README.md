# android-report

[`android-run-all`](../android-run-all/) の結果から、開発チームとマネージャー向けの**印刷・PDF 向けのレポート**（単一 HTML）を作るツールです。会議の資料として配れるように、A4 縦に印刷できる形に整えます。ブラウザの「印刷」→「PDF に保存」で PDF にできます。

- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は単一ファイルで、外部のフォント・画像・スクリプトを読み込みません
- レポートは、このツールが**決まった規則で**ローカルに作ります（AI に要約・分析させません）
- run-all の出力は読むだけで、書くのはレポートのファイルだけです

run-all は最後にこのツールを自動で実行し、実行日時のディレクトリに `report.html` を作って `index.html` からリンクします（`--no-report` で作りません）。過去の結果から作り直すときは、このツールを直接実行します。

## 使い方

```sh
python3 android-report/report.py output/MyApp/20261214-153012                 # report.html をそのディレクトリに作る
python3 android-report/report.py output/MyApp/20261214-153012 -o ~/report.html --csv items.csv
python3 android-report/report.py --print-rules > rules.json                    # 優先度の規則の雛形
python3 android-report/report.py output/MyApp/20261214-153012 --rules rules.json
```

| オプション | 説明 |
|---|---|
| `run_dir` | run-all の実行日時のディレクトリ（`output/<プロジェクト名>/<実行日時>`）。`summary.json` が必要です |
| `-o, --output FILE` | HTML の出力先（既定: `<run_dir>/report.html`） |
| `--json FILE` | レポートの内容（指標・改善項目・ホットスポット）を JSON にも書きます |
| `--csv FILE` | 改善項目の一覧を CSV（BOM 付き UTF-8）にも書きます |
| `--rules FILE` | 優先度の規則を変える JSON ファイル（下の「優先度の規則」） |
| `--compare DIR` | 比べる前回の実行日時のディレクトリ（既定: 同じプロジェクトの直前の実行） |
| `--no-compare` | 前回の結果と比べません |
| `--hotspots N` | 「ホットスポットの上位」の章に載せる件数（既定: 10） |
| `--top-files N` | 改善項目ごとに載せるファイルの数（既定: 5） |
| `--title TITLE` | レポートのタイトル（既定: run-all のプロジェクト名） |
| `--print-rules` | 既定の規則を JSON で表示して終了します |
| `-q` | 進捗とサマリーを表示しません |

引数の誤り（ディレクトリがない、run-all の結果ではない、規則のファイルの誤りなど）は「エラー: 」で始まるメッセージを出し、終了コード 2 で終わります。

## レポートの内容

| 章 | 内容 |
|---|---|
| 表紙・1. 全体の要約 | 実行日時・対象・優先度ごとの改善項目の数と、主な指標（規模・Java の割合・複雑さ・非推奨 API・テスト・循環依存・未使用リソース・書き方）。前回の結果があれば、前回の値と増減（「−3（改善）」「+2（悪化）」）を載せます。実行されなかったツールと理由も書きます |
| 2. 改善項目の一覧 | 各ツールの検出を種類ごとにまとめた項目を、優先度・件数の多い順に並べます。各項目に件数・前回の件数・主なファイル（件数の多い順）・対応の目安を載せます。前回あって今回なくなった項目も示します |
| 3. ホットスポットの上位 | `android-hotspots` の順位の上位（ビルド外のファイルを除く）。変更の回数・複雑さ・コード行・不具合修正らしいコミットの数・担当者の数・主な担当者の割合。一緒に変わることが多いファイルの組の上位 5 件。担当者の名前は載せません |

印刷しても区別できるように、優先度には記号（■ 高・▲ 中・○ 低）と線の種類（実線・破線・点線）を付けています。

### 数え方

- 件数は、各ツールの件数の数え方にそろえます。**ビルド外**（どのバリアントにも入らない場所）の検出と、**テスト用のソースセット**（各ツールの既定で対象にしないもの）は含めません
- コードの規模と複雑さの項目は、`code-metrics` の合計（`totals`）と同じ範囲（テストとビルド外を除く）で数えます
- 「Java のファイル」の主なファイルは、コード行の多い順です
- 「クラスの循環依存」は、循環の数を数え、主なファイルの代わりに循環しているクラスを示します

## 優先度の規則

改善項目ごとに既定の優先度を持ちます。**ホットスポットの上位（既定 10 件、ビルド外を除く）のファイルを含む項目は、優先度を 1 段上げます**（低 → 中、中 → 高。表に「↑ホットスポット（元は〇）」と示します）。

| 項目の ID | 項目 | 既定の優先度 |
|---|---|---|
| `stale-tests.broken` | 壊れている可能性が高いテスト | 高 |
| `stale-tests.suspect` | 要確認のテスト | 中 |
| `stale-tests.disabled` | 無効化されたテスト | 低 |
| `depgraph.cycles` | クラスの循環依存 | 高 |
| `deprecation.<ルール ID>` | 非推奨 API・古い書き方（ルールごとの項目） | ルールの重要度による（下の表） |
| `code-metrics.complexity` | 複雑度が閾値を超える関数 | 中 |
| `code-metrics.functionLines` | 行数が閾値を超える関数 | 中 |
| `code-metrics.classLines` | 行数が閾値を超えるクラス | 中 |
| `code-metrics.nesting` | ネストが閾値より深い関数 | 低 |
| `code-metrics.params` | 引数の数が閾値を超える関数 | 低 |
| `code-metrics.java` | Java のファイル | 低 |
| `unused-resources.unused` | 未使用リソース | 中 |
| `unused-resources.indirect` | 使われない定義からのみ参照されるリソース | 低 |
| `unused-resources.unknown` | ビルド外からのみ参照されるリソース | 低 |
| `unused-resources.test` | テストからのみ参照されるリソース | 低 |
| `visibility.unused` | 参照が見つからない宣言 | 中 |
| `visibility.private` | private にできる宣言 | 低 |
| `visibility.test` | 外からはテストだけが参照する宣言 | 低 |
| `visibility.internal` | internal にできる宣言 | 低 |
| `visibility.review` | 可視性を狭められるか要確認の宣言 | 低 |
| `var-to-val.val` | val にできる var | 低 |
| `var-to-val.public` | 公開されていて代入のない var | 低 |
| `var-to-val.review` | val にできるか要確認の var | 低 |
| `data-class.ready` | data class にできるクラス | 低 |
| `data-class.move` | プロパティをコンストラクタに移せば data class にできるクラス | 低 |
| `data-class.review` | data class にできるか要確認のクラス | 低 |
| `hardcoded.ui` | 画面に出る文字列の直書き | 中 |
| `hardcoded.magic` | マジックナンバー | 低 |
| `nonnull.nonnull` | NonNull にできる Nullable な型（「要確認」は載せない） | 低 |
| `gson-models.null` | NonNull なのに null が入りうる Gson のクラス（「確実」だけ。「要確認」「アノテーションのみ」は載せない） | 中 |
| `gson-models.shape` | Gson で作れない・注意が要る型（interface・`by lazy` など） | 中 |
| `gson-models.noname` | 難読化で JSON の名前が変わる Gson のクラス | 中 |
| `gson-models.default` | 既定値が使われない Gson のクラス | 低 |

非推奨 API は、`android-deprecation-scan` のルールの重要度で既定の優先度を決めます。

| ID | 重要度 | 既定の優先度 |
|---|---|---|
| `deprecation.high` | 高 | 高 |
| `deprecation.medium` | 中 | 中 |
| `deprecation.low` | 低 | 低 |
| `deprecation.info` | 情報 | 低 |

`unused-resources` の「動的参照の可能性」、`ui-files`・`mermaid`・`codestyle` の結果は、改善項目にしません。

### 規則を変える

`--print-rules` で既定の規則を JSON で表示できます。変えたいところだけを書いた JSON を `--rules` に渡します。

```json
{
  "priorities": {
    "depgraph.cycles": "medium",
    "deprecation.low": "off",
    "deprecation.async-task": "high"
  },
  "hotspotBoost": true,
  "hotspotTop": 20
}
```

| キー | 説明 |
|---|---|
| `priorities` | 項目の ID ごとの優先度。`high` / `medium` / `low`、または `off`（レポートに載せない）。非推奨 API は、ルール ID（`deprecation.async-task`）の指定が重要度（`deprecation.medium`）の指定より優先します |
| `hotspotBoost` | ホットスポットの上位のファイルを含む項目の優先度を上げるか（既定: `true`） |
| `hotspotTop` | 優先度を上げる基準にするホットスポットの上位の件数（既定: 10）。「ホットスポットの上位」の章の件数（`--hotspots`）とは別です |

知らないキー・項目の ID・値はエラーになります（書き間違いに気づけるように）。

## 前回の結果との比較

`run_dir` と同じプロジェクトのディレクトリ（`output/<プロジェクト名>/`）から、直前の実行日時のディレクトリを探して比べます。

- 主な指標の前回の値と増減、改善項目ごとの前回の件数、前回あって今回なくなった項目を載せます
- 前回と今回で、ツールの解析したバリアント（`--variant`）が違うときは注意を書きます
- 前回にないツールの結果は比べません
- 何回分もの推移のグラフは、まだありません（[今後の計画](../docs/roadmap.md)）

## 制限事項

- 各ツールの JSON の形に合わせて集計します。各ツールの JSON の形が変わったときは、このツールも合わせて直す必要があります
- 工数の目安はまだ付けません
- 優先度の規則は件数ではなく項目の種類で決めます（件数が多くても優先度は上がりません。並び順は同じ優先度の中で件数の多い順です）
- ホットスポットの上位による優先度の引き上げは、項目のファイルのパスとホットスポットのファイルのパスが一致するときだけです（`android-hotspots` と各ツールは、どちらもプロジェクトのルートからの相対パスを使います）
- ブラウザによって、印刷の改ページの位置や、表の見出しの繰り返しが少し違うことがあります。Chromium（Chrome・Edge と同じエンジン）の PDF 出力で確かめています
- 各ツールの解析の限界は、それぞれの README の「制限事項」を見てください

## ファイル構成

| ファイル | 内容 |
|---|---|
| `report.py` | 本体 |
| `template.html` | レポートの HTML の雛形（印刷向けの CSS） |
| `test_report.py` | テスト（`python3 test_report.py`。`testdata/sample` に git の履歴を付けて run-all を 2 回実行し、期待結果と比べます） |
| `testdata/sample/` | すべての改善項目に当たるダミーの Android プロジェクト |
| `testdata/expected.json` | `testdata/sample` の 1 回目の結果の期待値（`hotspotTop` を 1 にしたもの） |
