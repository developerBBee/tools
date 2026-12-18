# tools

AI の利用が禁止されたレガシー Android プロジェクトを改善するための、**ローカル完結型ツール**を集めたリポジトリ。

## 目的と前提

- 改善対象のプロジェクトでは AI の利用が禁止されている。対象のコードを AI に読ませたり、外部サービスへ送ったりしない
- そのため、AI を使わずに**ローカルだけで動く静的ツール**をこのリポジトリで作り、開発者が対象プロジェクトに対して自分で実行する
- Claude はこのリポジトリのツールを作る役割だけを担う。対象プロジェクトのコードを読む・解析する・編集することはしない
  - テストや動作確認には、このリポジトリ内で作ったダミーのサンプルプロジェクトを使う
- 対象プロジェクトの主な言語は **Kotlin**（Java も一部ある想定）

## ツールの必須要件

- **コードを外部に送信しない**: ネットワーク通信をしない。テレメトリ、外部 API、AI API などは使わない
- **Python 3.8 以上の標準ライブラリだけ**で動かす（pip install やビルドは不要にする）
- HTML を出力する場合は**単一ファイルで完結**させる。JS と CSS は埋め込み、CDN や Web フォントなどの外部リソースを読み込まない
- 対象プロジェクトのファイルは**読み取り専用**で扱う。書き換えるツールを作る場合は、既定を dry-run にして、明示的なオプションで書き込むようにする
- 出力（HTML / CSV / JSON など）は、ユーザーが指定した場所かカレントディレクトリに書く

## 構成と規約

- ツールごとにディレクトリを分ける（例: `android-depgraph/`）。各ディレクトリには次を置く
  - 本体スクリプト（`snake_case.py`。先頭の docstring に概要と使い方を書く）
  - `README.md`（日本語。使い方、オプション表、解析対象、制限事項、ファイル構成）
  - 必要に応じてテンプレート（`template.html`、`templates/`）
- CLI は `argparse` で作る。対話式にする場合も、引数と `-y` で対話を省略できるようにする
- 正規表現ベースの軽量解析で十分な場合はそれでよい。解析の限界は README の「制限事項」に明記する
- 生成物は `.gitignore` に追加する
- コミットメッセージは `Add tool: <name>` / `Modify <name>: <内容>` の形式にする

## ビルドバリアントの扱い

ソースを解析するツールは、ビルドバリアント（フレーバー × ビルドタイプ）で誤検知・見落としが出ないようにする。
原則・手順・チェックリストは [`docs/variant-support.md`](docs/variant-support.md) にまとめている。改修や新しいツールの作成の前に読むこと。

- Gradle の解析とソースセットの判定は、共通モジュール `android-common/android_variants.py` を使う。ツールごとに `src/<名前>/` の文字列で判定しない
- 判定するツールは、バリアントごとに判定してから合わせる（全ソースセットを単純に足し合わせない）
- 確実でないもの（どのバリアントにも入らない場所など）は、言い切らずに別の区分で見せる
- テスト用のソースセットは接頭辞（`test` / `androidTest` / `testFixtures` と、続く大文字）で判定する（`latest` はテストではない）
- 検証には `android-common/testdata/variant-sample/`（ケースは `CASES.md`）を使い、期待結果を各ツールの `testdata/` に置く

## 既存ツール

| ツール | 内容 |
|---|---|
| `android-common/` | 各ツールが共通で使うモジュール。`android_variants.py` は Gradle のフレーバー・ビルドタイプ・ソースセットを読み、バリアントとファイルの所属を求める。`testdata/variant-sample/` はバリアントの検証用サンプル |
| `android-depgraph/` | Kotlin / Java のクラス依存関係を静的解析し、単一 HTML で図示する |
| `android-deprecation-scan/` | 非推奨 API・古い書き方を検出し、重要度・置き換え方とともに単一 HTML / CSV / JSON で一覧化する |
| `android-unused-resources/` | 未使用リソースを、参照のたどり方で分類（未使用・使われない定義からのみ参照・ビルド外からのみ参照・テストのみ・動的参照の可能性）して単一 HTML / CSV / JSON で一覧化する。ビルドバリアントごとに判定して合わせ、`--variant` で 1 つを基準にできる |
| `android-code-metrics/` | Kotlin / Java のコードの規模（行数・Java の割合）と複雑さ（複雑度・関数の長さ・ネスト）を計測し、ツリーマップ付きの単一 HTML / CSV / JSON で可視化する。`--compare` で前回と比べられる |
| `android-ui-files/` | Activity / Fragment / View などのクラスとレイアウトファイルを関連付け、画面ツリーと一覧（「〇〇画面」のコメントから拾った画面名つき）を単一 HTML / CSV / JSON で出力する。同じクラスをソースセットごとに残し、一部のバリアントだけのもの・ビルド外のものに印を付ける。`--variant` で 1 つに絞れる |
| `android-mermaid/` | Kotlin / Java のソースから、Mermaid のクラス図・画面遷移図・ER 図（Realm / SQLite）と、Retrofit の API ドキュメント（OpenAPI）を作る。ビルドバリアントを指定でき（`android-common` を使う）、`--html` で単一 HTML も出力する |
| `android-stale-tests/` | test / androidTest から、メンテされておらずコンパイル・実行できない可能性が高いテスト（存在しない import・メンバー・リソース、依存関係にないライブラリ、無効化されたテストなど）を検出し、単一 HTML / CSV / JSON で一覧化する |
| `android-hotspots/` | git の履歴の変更の多さと複雑さ（`android-code-metrics` の JSON かコード行数）を掛け合わせてホットスポットを順位付けし、一緒に変わるファイルの組・担当者の偏りとともに単一 HTML / CSV / JSON で出力する |
| `android-codestyle/` | `.idea/codeStyles/Project.xml` と `codeStyleConfig.xml` を解析し、コードスタイルの設定（言語ごとのインデント・折り返し・import の並び・並び替えルールなど）を日本語の説明つきで単一 HTML / CSV / JSON / テキストで表示する |
| `android-run-all/` | 上の解析ツールを 1 つのプロジェクトに対してまとめて実行し、`output/<プロジェクト名>/<実行日時>/<ツール名>/` に結果と一覧の `index.html` を出力する。前回の結果があれば自動で比較する |
| `android-scaffold/` | マルチモジュール構成の Android プロジェクトの雛形を生成する |
| `placeholder-asset/` | 仮素材（枠線画像）の PNG / SVG を生成する |
