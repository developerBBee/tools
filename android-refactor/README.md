# android-refactor

解析ツールの結果（[`android-run-all`](../android-run-all/) の出力）を使って、**確実に直せるものだけを書き換える**ツールです。

| 種類（`--kind`） | 元にする結果 | 書き換え |
|---|---|---|
| `val` | [`android-var-to-val`](../android-var-to-val/) の「val にできる」 | `var` を `val` にします。本体のない setter（`private set` など）は `val` に書けないので消します |
| `private` | [`android-visibility`](../android-visibility/) の「private にできる」 | `private` を付けます。`public` / `internal` / `protected` と書いてあれば `private` に置き換えます |

- **既定では書き込みません**（dry-run）。差分（`refactor.patch`）と HTML のプレビュー（`refactor.html`）を出します。`--apply` を指定したときだけ、対象のファイルに書き込みます
- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は JS / CSS を埋め込んだ単一ファイルで、外部リソースを読み込みません
- AI は使いません。解析の結果と、決まった規則だけで書き換えます

`val` にすると、値が変わらないことがコードから分かり、意図しない再代入をコンパイラが防ぎます（[Coding conventions: Immutability](https://kotlinlang.org/docs/coding-conventions.html#immutability)）。使う範囲より広く公開された宣言を `private` にすると、どこから使われているかを追いやすくなります（[Visibility modifiers](https://kotlinlang.org/docs/visibility-modifiers.html)）。

## 使い方

```sh
# 1. run-all で解析する
python3 android-run-all/run_all.py /path/to/AndroidProject -y

# 2. 差分とプレビューを作る（書き込まない）
python3 android-refactor/refactor.py output/AndroidProject/
open refactor.html   # macOS の場合

# 3a. すべてを書き込む（確認を省くときは -y）
python3 android-refactor/refactor.py output/AndroidProject/ --apply

# 3b. HTML のチェックボックスで選んで「選択を保存」した JSON の分だけ書き込む
python3 android-refactor/refactor.py output/AndroidProject/ --select ~/Downloads/refactor-selection.json --apply

# 3c. 差分を git で当てる（対象のプロジェクトのルートで）
cd /path/to/AndroidProject && git apply /path/to/refactor.patch
```

```sh
# 種類・場所を絞る
python3 android-refactor/refactor.py output/AndroidProject/ --kind val
python3 android-refactor/refactor.py output/AndroidProject/ --include 'app/src/main/*' --exclude '*/legacy/*'

# run-all を使わず、各ツールの JSON を渡す
python3 android-refactor/refactor.py --project /path/to/AndroidProject \
    --var-to-val var-to-val.json --visibility visibility.json
```

書き込んだあとは、ビルドとテストで確かめてください。解析の結果は古くなるので、run-all を実行し直してください（古い結果のまま実行しても、同じ変更を二重には当てません。下の「古い結果の扱い」）。

| オプション | 説明 |
|---|---|
| `results` | run-all の実行日時のディレクトリ（`output/<名前>/<実行日時>/`）。`output/<名前>/` を指定すると、いちばん新しい実行を使います |
| `--project DIR` | 対象のプロジェクトのルート（既定: run-all の `summary.json` の `project`） |
| `--var-to-val JSON` | `android-var-to-val` の `--json` の出力（run-all の結果より優先します） |
| `--visibility JSON` | `android-visibility` の `--json` の出力（run-all の結果より優先します） |
| `--kind KIND` | 書き換えの種類（`val` / `private`）。複数指定できます。既定は両方 |
| `--include GLOB` | このパス（ルートからの相対パスの glob）のファイルだけを対象にします。複数指定できます |
| `--exclude GLOB` | 対象から外すパス（ルートからの相対パスの glob）。複数指定できます |
| `--select JSON` | HTML の「選択を保存」で保存した JSON。選んだ変更だけを当てます |
| `-o, --output` | 出力 HTML（既定: `refactor.html`） |
| `--patch PATH` | 出力する差分（既定: `refactor.patch`） |
| `--csv PATH` | 変更の一覧を CSV（BOM 付き UTF-8）でも出力します |
| `--json PATH` | 変更の一覧を JSON でも出力します |
| `--apply` | 選んだ変更を対象のファイルに書き込みます（既定は書き込みません） |
| `-y, --yes` | `--apply` の確認を省きます。端末から実行していないとき（パイプ・CI など）は、`-y` がないと書き込みません |
| `-q, --quiet` | サマリーの表示を抑制します |

終了コードは、成功なら 0、引数の誤り（存在しないディレクトリ、別のツールの JSON、対象のプロジェクトが分からない、`--apply` で確認できないなど）なら 2 です。メッセージは「エラー: 」で始まります。

## 書き換えの規則

### 対象にするもの

- `android-var-to-val` の「val にできる」と、`android-visibility` の「private にできる」だけです。「公開・代入なし」「要確認」「テストからのみ参照」「参照が見つからない」などは書き換えません（確かめが必要なため）
- どのバリアントにも入らない場所（ビルド外）の検出は書き換えません（件数だけを示します）
- `--include-tests` で解析した結果なら、テストのファイルの `var` も対象になります（run-all の既定どおりなら対象になりません）

### `var` → `val`

- 解析の結果の位置（`column`）にある `var` を `val` にします。分解宣言（`var (a, b) = pair`）・コンストラクタのプロパティ（`class A(private var x: Int)`）も同じです
- 本体のない setter（`private set` など）があるプロパティは、setter を消します。setter だけの行は行ごと消します
- 以前の版の `android-var-to-val` の結果（`setter` の項目がないもの）では、メンバー・トップレベルのプロパティは書き換えません（`private set` が残るおそれがあるため）。run-all を実行し直してください

### `private` にする

- 宣言の名前の前のキーワード（`fun` / `val` / `var` / `class` / `object` / `interface` / `typealias`）から、その前に続く修飾子をさかのぼります
- 修飾子に `public` / `internal` / `protected` があれば `private` に置き換えます。なければ、修飾子の先頭（アノテーションの後）に `private ` を入れます。Kotlin のコーディング規約の修飾子の順序（アノテーションの後、ほかの修飾子の前に可視性）に合わせています（[Modifiers order](https://kotlinlang.org/docs/coding-conventions.html#modifiers-order)）

| 前 | 後 |
|---|---|
| `class Shapes {` | `private class Shapes {` |
| `internal fun area(s: Size)` | `private fun area(s: Size)` |
| `const val INNER = 1` | `private const val INNER = 1` |
| `@Suppress("…") val tag = "t"` | `@Suppress("…") private val tag = "t"` |
| `var total = 0` ＋ 次の行の `private set`（両方の種類） | `private val total = 0`（setter の行を消す） |

### 古い結果の扱い

解析のあとにソースが変わっていることがあるため、書き換える前に確かめます。

| 状態 | 条件 | 書き換え |
|---|---|---|
| 適用できる | 検出の行（JSON の `code`）が、今のソースの同じ行と一致する | する |
| 適用できる（行が移動） | 同じ行は違うが、同じ内容の行がファイルに 1 つだけある | する（その行に当てる） |
| 古い結果 | 一致する行がない・2 つ以上ある、ファイルがない | しない |
| 位置を特定できない | 行は一致するが、`var`・名前・キーワードが見つからない、可視性が解析のときと違う、ほかの変更と同じ位置を書き換えるなど | しない |

- `--apply` は、計画を作ってから書き込むまでの間にファイルが変わっていたら、書き込みをやめます（終了コード 2）
- 改行（LF / CRLF）・BOM・ファイルの最後の改行の有無はそのまま残します。文字コードは UTF-8 だけを扱います（読めないファイルは「位置を特定できない」にします）

## HTML の操作

- 上のカード: 種類ごとの「適用できる」件数と、選んだ変更の件数。種類のカードをクリックすると表示を切り替えます（`--kind` の結果と同じになります）
- タブ: 「適用できるもの」と「適用できないもの（古い結果など）」。適用できないものには理由を出します
- ファイルごとに、変更の前後の行（`-` / `+`）を表示します。チェックボックスで当てる変更を選びます。「表示中をすべて選ぶ」「表示中の選択を外す」で、表示している種類・タブの変更をまとめて選べます
- 「選択を保存」で、選んだ変更（表示している種類のもの）を `refactor-selection.json` に保存します（ブラウザのダウンロード。ネットワークは使いません）。`--select` に渡すと、その変更だけを当てます

## 出力

- 差分（`refactor.patch`）: unified diff。パスは `a/<ルートからの相対パス>` / `b/…` なので、対象のルートで `git apply` / `patch -p1` で当てられます。`--apply` を付けたときも、書き込んだ内容と同じ差分を出します
- CSV の列: `id, kind, state, selected, file, line, newLine, name, declKind, container, variants, before, after, reason`（列を足すときは末尾に足します）
- JSON: `meta`（`tool`・対象のプロジェクト・元にした結果の作成日時 `sources`・種類ごとの件数 `counts`・状態ごとの件数 `states`・選んだ件数・注意 `warnings` など）と `changes`（変更ごとの `id`・種類・状態・場所・前後の行 `lines`・理由・選んだか）
- `--select` の JSON: `{"tool": "android-refactor", "ids": ["val:<パス>:<行>:<名前>", ...]}`。`id` は種類・解析したときのパス・行・名前です

## 制限事項

- 書き換えの正しさは、元の解析ツールの判定によります。解析ツールの制限事項（名前での結び付け、コード生成からの参照が分からない、リフレクションの可能性は手がかりで見分けて「要確認」にするので見落とすことがある、など）は、そのまま当てはまります。書き込んだあとは、必ずビルドとテストで確かめてください
- `private` を付ける位置は、宣言の名前と同じ行にあるキーワードと修飾子から決めます。修飾子とキーワードを別の行に書いた宣言（`internal` の次の行に `fun foo()`）は「位置を特定できない」にします
- 行の照合は、解析ツールが JSON に書いた行（長い行は途中を「…」で省いたもの）で行います。省いた部分だけが変わった行は、変わっていないとみなします（その場合も、`var`・名前・キーワードが見つからなければ書き換えません）
- `data` を付ける（`android-data-class`）・未使用リソースを消す（`android-unused-resources`）などは扱いません（動きが変わる・動的な参照のおそれがあるため。`docs/roadmap.md`）
- run-all には組み込んでいません（解析ではなく書き換えのツールのため）

## ファイル構成

| ファイル | 内容 |
|---|---|
| `refactor.py` | 本体 |
| `template.html` | HTML のテンプレート（データを埋め込んで出力します） |
| `test_refactor.py` | テスト（`python3 -m unittest test_refactor`）。サンプルを `android-var-to-val`・`android-visibility` で解析してから書き換えます |
| `testdata/sample/` | 書き換えのケースを集めたダミーのプロジェクト（アノテーション・`private set`・コンパニオン・CRLF・BOM・最後の改行なし・長い行など） |
| `testdata/expected.patch` | サンプルの期待する差分 |
