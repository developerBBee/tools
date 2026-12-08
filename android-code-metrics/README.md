# android-code-metrics

Android プロジェクトの Kotlin / Java コードの規模と複雑さを計測し、ブラウザでローカルに開ける単一 HTML のレポートで可視化するツールです。CSV と JSON でも出力できます。

- **Python 3.8 以上の標準ライブラリだけ**で動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。出力される HTML も、外部 CDN やネット接続を使いません
- 対象プロジェクトのファイルは読むだけで、書き換えません
- コンパイルせず、ソースを直接解析します

リファクタリングする場所を決めるときや、改善の進み具合（Java から Kotlin への移行、複雑な関数の数）を追うときに使います。

## 使い方

```sh
python3 code_metrics.py /path/to/AndroidProject -o metrics.html
open metrics.html   # macOS の場合
```

改善の進み具合を追う場合は、JSON を保存しておき、次回の実行時に `--compare` で比べます。

```sh
python3 code_metrics.py /path/to/AndroidProject -o metrics.html --json metrics-2026-12.json
# …リファクタリング…
python3 code_metrics.py /path/to/AndroidProject -o metrics.html --json metrics-2027-01.json --compare metrics-2026-12.json
```

| オプション | 説明 |
|---|---|
| `-o, --output` | 出力する HTML のパス（既定: `code-metrics.html`） |
| `--json PATH` | 計測結果を JSON でも出力します（`--compare` の入力に使えます） |
| `--compare JSON` | 前回の `--json` の出力と比べて、増減を表示します（ターミナルと HTML の両方） |
| `--csv PATH` | 関数ごとの計測結果を CSV でも出力します（BOM 付き UTF-8 なので Excel でそのまま開けます） |
| `--csv-files PATH` | ファイルごとの計測結果を CSV でも出力します |
| `--exclude-tests` | `src/test`, `src/androidTest` などのテスト用ソースセットを除外します（既定では含めます） |
| `--exclude GLOB` | 除外するパスを、ルートからの相対パスの glob で指定します。複数指定できます（例: `--exclude '*/legacy/*'`） |
| `--max-complexity N` | 複雑度の閾値（既定: 14） |
| `--max-function-lines N` | 関数のコード行数の閾値（既定: 60） |
| `--max-nesting N` | ネストの深さの閾値（既定: 4） |
| `--max-params N` | 引数の数の閾値（既定: 5） |
| `--max-class-lines N` | クラスのコード行数の閾値（既定: 600） |
| `--max-compose-nesting N` | `@Composable` 関数のネストの深さの閾値（既定: 6） |
| `--max-compose-params N` | `@Composable` 関数の引数の数の閾値（既定: 8） |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q` | 進捗とサマリーの表示を抑制します |

閾値は「この値を超えたら要注意」として数える値です。既定値は detekt の既定値（`CyclomaticComplexMethod`・`LongMethod`・`NestedBlockDepth`・`LongParameterList`・`LargeClass`）に合わせています。

### `@Composable` 関数の閾値

`@Composable` が付いた関数は、ネストの深さと引数の数だけ Compose 用の閾値（既定: ネスト 6、引数 8）で判定します。複雑度と行数の閾値は通常の関数と同じです。

- ネスト: `Surface { Column { Row { Button(onClick = { ... }) { ... } } } }` のように、レイアウトのラムダがそのままネストに数えられるため、通常の関数より深くなりやすい
- 引数: 状態とイベントのコールバック、`modifier` を受け取るため多くなりやすい。detekt のドキュメントでも、Compose では `LongParameterList` の閾値を上げることを推奨しています
- 既定値の 6 / 8 は detekt の既定値ではなく、このツールで決めた目安です。チームの基準に合わせて `--max-compose-nesting` / `--max-compose-params` で変えてください。通常の関数と同じ基準にする場合は `--max-compose-nesting 4 --max-compose-params 5` を指定します

HTML の一覧では `@Composable` 関数に「Compose」の印を付け、CSV / JSON には `composable` の列（1 / 0）を出力します。

## 解析対象

- `*.kt` と `*.java` のファイル（`.kts` は対象外です）
- 以下は対象外です
  - `build/`, `out/`, `generated/`, `intermediates/` などの生成物（`src/` の外にあるもの）
  - `.gradle/`, `.idea/`, `.git/` など
- モジュールは、`build.gradle(.kts)` がある最も近い親ディレクトリで判定します（例: `:core:data`）
- テスト用のソースセット（名前に `test` を含むもの）は計測しますが、合計や閾値を超える数には含めません。「テストのコード行」として別に表示します

## 計測する指標

| 単位 | 指標 | 数え方 |
|---|---|---|
| ファイル | 行数 | コード行・コメント行（コメントだけの行）・空行に分けて数えます |
| 関数 | コード行数 | 宣言の行から本体の終わりまでのうち、コメントと空行を除いた行数 |
| 関数 | 複雑度 | 循環的複雑度（McCabe）の簡易版。1 に、次の数を足します |
| | | Kotlin: `if` `for` `while` `catch` `&&` `\|\|` `?:`、`when` の分岐（`else` 以外） |
| | | Java: `if` `for` `while` `catch` `case` `&&` `\|\|`、三項演算子 `? :` |
| 関数 | ネストの深さ | 関数の中の `{ }` の最大の深さ（ラムダ・`when` のブロックを含みます） |
| 関数 | 引数の数 | 宣言の引数の数（既定値のある引数も数えます） |
| クラス | コード行数・関数の数・複雑度の合計 | ネストしたクラスは `Outer.Inner` として別に数えます |

関数として数えるもの:

- Kotlin: `fun`（ブロック本体と `=` の式本体）、`init { }`、`constructor(...) { }`、プロパティの `get()` / `set()`（`count.get` のように表示します）
- Java: メソッド、コンストラクタ、`static { }`
- 本体のない宣言（`abstract`、interface のメンバー）は数えません
- ローカル関数・ラムダ・無名クラス（`object : Foo { }`、`new Foo() { }`）は、外側の関数の一部として数えます

コメントと文字列リテラルの中は数えません（`"if (x)"` の `if` など）。

## HTML レポートの操作

| タブ | 内容 |
|---|---|
| マップ | ツリーマップ。モジュール → パッケージ → ファイルの階層で、面積がコード行、色が「最大の複雑度」「閾値を超える関数の数」「言語（Kotlin / Java）」のどれかを表します |
| 関数 | 関数ごとの複雑度・行数・ネスト・引数。閾値を超える値は赤で表示します。「表示」で閾値を超えるものだけに絞り込めます |
| クラス | クラスごとの行数・関数の数・複雑度 |
| ファイル | ファイルごとのコード行・コメント行・関数の数・複雑度 |
| モジュール | モジュールごとのコード行・Java の割合・平均の複雑度・複雑度の分布 |

- 上部の「閾値を超えるもの」の数字をクリックすると、該当する関数（またはクラス）の一覧を表示します
- 左側で、モジュール・ソースセット（既定は「テスト以外」）・言語で絞り込めます。検索は一覧のタブに適用します
- マップでは、ディレクトリの見出しか斜線の領域をクリックすると拡大し、上部のパンくずで戻ります。ファイルをクリックすると、右に関数の一覧を表示します
- `--compare` を使うと、上部のカードとモジュールのタブに前回との差を表示します（絞り込みを解除しているときだけ）。複雑度・行数などが減ると緑、増えると赤です
- 「CSV」ボタンで、表示中のタブの一覧を書き出します
- `/` で検索欄へ移動し、`Esc` で詳細を閉じます

## 制限事項（構文解析をしない軽量な解析のため）

- 複雑度は簡易版です。detekt は `break`・`continue`・スコープ関数（`let` など）も数えるため、detekt の値とは一致しません。プロジェクト内で比べる目安として使ってください
- Kotlin の文字列テンプレート `${...}` の中のコードは、文字列として扱います（分岐を数えません）
- クラスの本体に直接書いたラムダ（`val listener = View.OnClickListener { ... }` など）は、どの関数にも含めません（ファイルの行数には含めます）
- Kotlin の式本体（`fun f() = ...`）の終わりは、行末や次の行の先頭の記号（`.` `?:` `&&` `else` など）から推定します
- Java のメソッドは `名前(...) {` の形から判定します。コンストラクタは、名前がクラス名と同じときだけ判定します
- Java の `{ }` のない `if` / `for` はネストの深さに数えません
- `src/` の中にチェックインされた自動生成のコードは計測されます。`--exclude` で除外してください
- `@Composable` 関数は、`fun` の直前の注釈（`@Composable` か `@androidx.compose.runtime.Composable`）と修飾子から判定します。`typealias` などで別名を付けた注釈や、プロパティの getter に付けた `@Composable` は判定しません
- `--compare` で、Compose 用の閾値がない古い版の JSON と比べる場合、Compose 用の閾値の違いは無視します
- 文字コードは UTF-8 として読み、読めない場合は Shift_JIS（cp932）として読みます

## 開発

```sh
python3 -m unittest -v test_code_metrics.py
```

`testdata/sample/` はテスト用のダミーのプロジェクトです。関数とクラスの宣言の行に `expect: 関数名 class=... cc=... nest=... params=... lines=...` のような印のコメントを付けていて、実際の計測結果と完全に一致すること（印のない関数・クラスが検出されないこと）を確かめます。解析を変更したときは、サンプルにも例を追加してください。書式は `testdata/sample/README.md` にあります。

## ファイル構成

- `code_metrics.py` — 走査・計測・出力
- `template.html` — HTML レポート（`code_metrics.py` がデータを埋め込んで出力します）
- `test_code_metrics.py` / `testdata/` — テスト
