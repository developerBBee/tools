# android-code-reader

長い・入り組んだ関数を読むための**読解ガイド**を作るツールです。Kotlin / Java のファイルを指定すると、関数ごとに次の情報を付けた単一の HTML（と JSON）を出力します。

- **行の到達条件**: 選んだ行が実行される条件。外側の `if` / `when` / `switch` と、前にある `return` などを合わせて示します
- **変数**: 引数・ローカル変数・クラスのプロパティを色分けし、宣言・代入・参照の行を一覧にします
- **`this` / `it` の対象**: `apply` や `let` などの中で、`this` / `it` が何を指すかを示します
- **処理の目次**: 空行・コメント・分岐で分けたまとまり
- **フローチャート**: 分岐・ループ・`return`・例外の流れ
- **呼び出し先・出口**: 呼んでいる関数、関数を抜ける場所、同じファイルの中の呼び出し元

AI は使いません。決まった規則で、コードから機械的に導けることだけを示します（「注文を確定する処理」のような意味の説明はしません）。Python 3.8 以上の標準ライブラリだけで動き、ネットワーク通信をせず、対象のファイルは読むだけです。

> **出力の扱い**: HTML と JSON には**対象のソースコードがそのまま入ります**。共有する相手と置き場所は、ソースコードと同じように扱ってください。

## 使い方

```sh
# ファイルのすべての関数（複雑な順に並び、HTML の中で切り替える）
python3 android-code-reader/code_reader.py app/src/main/java/com/example/OrderPresenter.kt

# 関数を選ぶ
python3 android-code-reader/code_reader.py OrderPresenter.kt -f submit
python3 android-code-reader/code_reader.py OrderPresenter.kt --line 120     # 120 行目を含む関数

# 関数の一覧を、複雑な順に表示する
python3 android-code-reader/code_reader.py OrderPresenter.kt --list
```

どの関数から読むかは、`android-code-metrics`（複雑さ）や `android-hotspots`（変更の多さ）の結果で決められます。

| オプション | 内容 |
|---|---|
| `FILE ...` | Kotlin / Java のファイル（`.kt`・`.kts`・`.java`）。複数指定できます |
| `-f`, `--function NAME` | この関数だけを出します（`関数名` か `クラス名.関数名`）。複数指定できます。同じ名前の関数はすべて出します |
| `--line N` | N 行目を含む関数だけを出します（ファイルが 1 つのとき） |
| `-o`, `--output` | 出力する HTML（既定: `code-reader.html`） |
| `--json PATH` | 解析結果を JSON でも出力します |
| `--project DIR` | プロジェクトのルート。既定は、ファイルから上にたどって `settings.gradle(.kts)` のある場所です |
| `--list` | 関数の一覧を表示して終了します |
| `--title` | HTML に表示するタイトル |
| `-q`, `--quiet` | サマリーを表示しません |

引数の誤りは「エラー: 」で始まるメッセージを出し、終了コード 2 で終わります。

## HTML の見方

- **ソースの行を押す**と、右の「この行」に、実行される条件・`this` / `it` の対象・使っている変数が出ます。条件の元になった行は、行番号がオレンジ色になります。上下の矢印キーでも行を移れます
- **変数名を押す**と、その変数が関数全体で色付きになります。下線付きの太字は代入です。最初は、代入のあるローカル変数のうち、よく出るもの（最大 3 つ）に色が付いています
- 行番号の横の `⏎` は、関数を抜ける場所です
- `this` / `it` には点線の下線が付きます。オレンジ色の点線は推定です
- 「フローチャート」の枠や文を押すと、その行を選びます。点線の枠は、あとで呼ばれる処理（リスナーなど）です

### 行の到達条件

「次のすべてが成り立つとき」に、その行を通ります。条件には次のものがあります。

| 表示 | もとになるコード |
|---|---|
| `x` が true / false | `if`・`while`・条件だけの `when`・`require` / `check`。`&&` と `\|\|` は、分けて言えるときだけ分けます |
| `x` が null / null でない | `?:`・`?.let { }` など・`requireNotNull` / `checkNotNull` |
| `x` が `A` / `B` のどれかに一致 | `when`・`switch`。Java で前の `case` から続くときは、そのラベルも含みます |
| 例外が起きた / 起きなかった | `try` / `catch` |
| 〜の繰り返しの中、〜に渡した処理が呼ばれたとき | ループ、ラムダ、無名オブジェクトの関数 |
| 〜の途中で、n 行目の return を通っていない | ループなどの中の `return`。くり返しごとに条件が変わるため、どの条件かは言いません |

- 「n 行目の return で抜けていないため」は、前にある `return`・`throw`・`break`・`continue` から逆に言える条件です
- 「⚠ このあと `x` に代入しているため…」は、条件を調べた**あと**で変数が変わっている可能性があるものです。条件は、調べた時点のものとして読んでください

## ビルドバリアント

ファイルがどのビルドバリアントに入るかを、関数名の横に示します（一部のバリアントだけなら「free のみ」など、どれにも入らなければ「ビルド外」）。判定は `android-common` を使います。関数の中の解析は、バリアントによって変わりません。`settings.gradle` が見つからないとき・Gradle を読めないときは示しません。

## 制限事項

正規表現とかっこの対応による軽量な解析で、**型は解決しません**。

- **到達条件**
  - 呼び出した関数が例外を投げること・`Nothing` を返す自作の関数（必ず例外を投げる `fail()` など）は、考えません。標準の `error()` / `TODO()` / `require` / `check` などは名前で判定します
  - 変数への代入の注意は、この関数の中の代入だけを見ます。呼び出した関数や別のスレッドがプロパティを変えることは分かりません
  - 値の意味は考えません（`x > 3` と `x < 1` が両立しないことなどは分かりません）。スマートキャストや `sealed` の網羅も見ません
  - Java の三項演算子 `a ? b : c` は分けません
- **`this` / `it`**: 標準のスコープ関数・コレクションの関数は**名前で**判定します。同じ名前の自作の関数があると誤ります。それ以外のラムダの `it` は「〜から渡される引数」とだけ示し、`this` は受け手を持つラムダ（DSL など）の可能性を注記します
- **変数**: `apply` などの中で、受け手のプロパティとクラスのプロパティの名前が同じとき、`this.` のない参照はクラスのものとして数えます。継承したプロパティは出ません。`list.add(x)` や `a[i] = x` のような中身の変更は、代入ではなく参照です
- **呼び出し先**: 「このファイルの関数」は、受け手がない（または `this.` の）呼び出しを名前で結び付けます。オーバーロードは区別しません。ほかのファイルからの呼び出しは調べません
- **対象の関数**: 本体のある関数・コンストラクタ・`init`・getter / setter です。プロパティに入れたラムダ（`val f = { … }`）と `by lazy { }` は、1 つの関数としては出ません

## ファイル構成

| ファイル | 内容 |
|---|---|
| `code_reader.py` | 本体（CLI・変数・`this` / `it`・目次・呼び出し先・出力） |
| `statements.py` | 関数の本体を文の木に分け、到達条件を求める内部モジュール |
| `template.html` | HTML のテンプレート |
| `test_code_reader.py` | テスト |
| `testdata/sample/` | ダミーのサンプル |
| `testdata/random_program.py` | ランダムな関数を作って実行し、到達条件が正しいことを確かめるテスト用のモジュール |

`android-code-metrics`（関数の検出と複雑度。同じ値になります）と `android-common`（ビルドバリアント）を使うので、同じリポジトリの配置のまま実行してください。

テスト: `python3 -m unittest discover -p 'test_*.py'`（到達条件を多めに確かめるときは `READER_SEEDS=700` を付けます）

## 参考（公式ドキュメント）

- スコープ関数の `this` / `it`: [Scope functions](https://kotlinlang.org/docs/scope-functions.html)
- ラベル付きの `return` / `break`: [Returns and jumps](https://kotlinlang.org/docs/returns.html)
- `if` / `when` / `try`: [Conditions and loops](https://kotlinlang.org/docs/control-flow.html)、[Exceptions](https://kotlinlang.org/docs/exceptions.html)
- Java の `switch` の fallthrough: [The switch Statement](https://docs.oracle.com/javase/tutorial/java/nutsandbolts/switch.html)
