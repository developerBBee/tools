# android-nonnull

Kotlin の Nullable な型（`String?` など）のうち、**NonNull（`String`）に変えられるもの**を検出し、ローカルで開ける**単一の HTML**（と CSV / JSON）に一覧化する静的解析ツールです。

- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は JS / CSS を埋め込んだ単一ファイルで、外部リソースを読み込みません
- 対象プロジェクトのファイルは読むだけで、書き換えません

Nullable と NonNull の違いは、Kotlin の公式ドキュメントの [Null safety](https://kotlinlang.org/docs/null-safety.html) を参照してください。

## 使い方

```sh
python3 android-nonnull/nonnull.py /path/to/AndroidProject
open nonnull.html   # macOS の場合

# CSV・JSON も出力
python3 android-nonnull/nonnull.py /path/to/AndroidProject --csv nonnull.csv --json nonnull.json

# 前回の JSON と比べる
python3 android-nonnull/nonnull.py /path/to/AndroidProject --json now.json --compare last.json

# 1 つのビルドバリアントに入るファイルだけを表示する
python3 android-nonnull/nonnull.py /path/to/AndroidProject --variant freeDebug
```

`android-common/` と同じ階層に置いてください。

| オプション | 説明 |
|---|---|
| `project` | Android プロジェクトのルートディレクトリ |
| `-o, --output` | 出力 HTML（既定: `nonnull.html`） |
| `--csv PATH` | 検出結果を CSV（BOM 付き UTF-8）でも出力します |
| `--json PATH` | 検出結果を JSON でも出力します（`--compare` の入力に使えます） |
| `--compare JSON` | 前回の `--json` の出力と比べて、判定ごとの増減と、解消・新規の件数を表示します |
| `--include-tests` | テスト用のソースセットの宣言も検出します。既定は検出しません。**テストが null を渡す・代入するものは、指定しなくても検出から外します** |
| `--exclude GLOB` | 除外するパス（ルートからの相対パスの glob）。複数指定できます。除外したファイルの中の代入・呼び出しは探しません |
| `--ignore-reflection KIND` | リフレクション・デシリアライズの手がかりのうち、使わないもの（`string`・`class`・`model`・`keep`・`all`）。複数指定できます。種類の意味は [`android-var-to-val`](../android-var-to-val/README.md#リフレクションの可能性) と同じです |
| `--variant NAME` | このビルドバリアントに入るファイルの検出だけを表示します。判定は、指定しても常にすべてのバリアントで行います |
| `--list-variants` | ビルドバリアントの一覧を表示して終了します |
| `--title TITLE` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q, --quiet` | 進捗とサマリーの表示を抑制します |

終了コードは、成功なら 0、引数の誤りなら 2 です。メッセージは「エラー: 」で始まります。

## 判定

### 対象と、調べる値

型に `?` を書いた、次の宣言を調べます。**入る値がすべて NonNull と確かめられたものだけ**を出します。

| 種類 | 調べる値 |
|---|---|
| ローカル変数・プロパティ・トップレベル | 初期値と、すべての代入。独自の `get()` だけのものは、その戻り値 |
| コンストラクタの引数 | 既定値と、すべての生成（`Foo(...)`・継承・`this(...)`・列挙子・Java の `new Foo(...)`・data class の `copy(...)`）。`var` なら代入も |
| 関数の引数 | 既定値と、すべての呼び出し |
| 関数の戻り値 | すべての `return`（本体が式なら、その式） |

### 判定の区分

| 区分 | 意味 |
|---|---|
| `NonNull にできる` | このプロジェクトの中で入る値が、すべて NonNull |
| `要確認` | 入る値はすべて NonNull だが、下の理由があるもの |

`要確認` の理由:

| 理由 | 確かめること |
|---|---|
| **JSON などのモデル** | Gson などで作るクラスのプロパティ・コンストラクタの引数。**Gson は Kotlin の NonNull を守らない**ため、JSON の項目がない・null のとき、型を NonNull にしても null（数値・真偽値は 0・false）が入ります。サーバーの仕様で必ず入る項目かを確かめてください（[Gson の README](https://github.com/google/gson/blob/main/README.md) に、Kotlin の NonNull の型はサポートしないと書かれています） |
| **値の元がモデルのプロパティ** | `val title: String? = user.title` のように、モデルの NonNull のプロパティを読んだ値。型の上では NonNull でも、実行時に null のことがあります。`user.title ?: ""` のように確かめた値には付けません |
| Room の `@Entity` / Realm のモデル | 列・項目が必須に変わり、スキーマの移行が必要になります |
| クラスのアノテーション・`::class` を渡している・`-keep` ルール・同じ名前の文字列 | ライブラリがリフレクションで値を入れないか。同じ名前の文字列は、`var` と関数だけを見ます |
| アノテーション（`@Inject`・`@BindingAdapter`・`@JvmField` など） | ライブラリが null を渡さないか。`@Suppress`・`@JvmStatic`・`@StringRes` などは対象外です |
| `open` | サブクラスの override も合わせて直す必要があります |
| 参照（`::name`） | 関数型が変わります。渡した先が Nullable の型を求めているとコンパイルできません |
| 型を省いた `var` の初期値に使っている | `var y = x` のあとで `y = null` としているもの。`y` の型を書き足す必要があります |
| Java から getter・関数を使っている `Int?` など | Java から見た型が、`Integer` から `int` などに変わります |

### 出さないもの

- 初期値・既定値・代入・引数・戻り値のどれかに **null が入りうるもの**。`var x: Foo? = null` のあとで NonNull の値だけを代入しているもの（`lateinit` の候補）も出しません
- 値の型を追えないもの（ライブラリ・Java のメソッドの戻り値など）
- 呼び出しが見つからない関数・クラスの引数。テストだけが呼んでいるものも含みます
- `override`、`abstract`、`interface`、`expect` / `actual`、`external`、委譲（`by`）、独自の `set`、`vararg`、`operator` / `infix` の引数、`T?`（型パラメーター）、`View` の `AttributeSet?`、`List<String?>` の中の `?`
- Java の宣言、レイアウトの双方向データバインディング（`@={…}`）で値が入るもの、データバインディングから呼ぶ関数の引数

理由ごとの件数は、JSON の `meta.skipped` に入ります。

### NonNull とみなす値

- リテラル、文字列テンプレート、`x!!`、`x ?: NonNull の値`、`as Foo`、比較、ラムダ、`object`、`Foo::class`
- コンストラクタ（ライブラリのものを含む）、列挙子、`object`
- このプロジェクトの Kotlin の、NonNull の型を書いた（または型を省いて値から分かる）変数・プロパティ・関数
- 標準ライブラリの一部（`listOf`・`orEmpty`・`trim`・`toString` など）、`getString(R.string.x)`・`requireContext()` など
- `if` / `when` / `try` の式は、すべての分岐が NonNull のとき
- null を確かめたあとの、値の変わらないローカル変数・引数（`if (x != null) { … }`・`if (x == null) return`・`x ?: return`）

### 除外のコメント

```kotlin
val cache: String? = "" // nonnull:ignore
// nonnull:ignore-next-line
val key: String? = ""
```

## ビルドバリアント

- **値は、すべてのバリアントで探します**。宣言と代入・呼び出しのファイルが、同じバリアントに入りうるときだけ数えます
  - 例: `src/main` の関数に `src/free` のコードだけが null を渡していても、出しません
  - 例: `src/free` と `src/paid` に同じ名前のクラスがあるとき、`src/main` から見た型は、両方で NonNull のときだけ NonNull とみなします
- どのバリアントにも入らない場所（`src/old` など）が null を入れるものも、安全側に外します。その場所の宣言は「ビルド外」として分け、件数に含めません
- `--variant` は表示の絞り込みです（HTML でバリアントを選んだ結果と同じ）

## 出力

- CSV の列: `status, kind, name, visibility, module, sourceSet, file, line, container, code, reasons, variants, type`（列を足すときは末尾に足します）
- JSON: `meta`（件数 `counts`・`kindCounts`・`skipped` など）と `findings`（CSV と同じ項目と、入るバリアントの一覧 `in`（すべてなら `null`）、外す `?` の位置 `nullableAt`（`[行, 列]`、1 始まり））
- HTML: 判定のカード・検索・種類・モジュール・ソースセット・ビルドバリアントで絞り込めます。行をクリックすると、理由と直し方を表示します

## 制限事項

- 構文と名前による軽量な解析です。このプロジェクトの宣言と、標準ライブラリの一部の型だけを解決します。確かめられないものは出さないので、**見落としがあります**
- **検出は 1 段ずつ**です。`a` を NonNull にすると `b` もできるようになる場合、`b` は `a` を直したあとの再実行で出ます
- 大文字で始まるライブラリの関数は、コンストラクタか、その名前の型を返す関数とみなします（NonNull）
- ライブラリのクラスを継承したクラスの中では、継承したメンバーと同じ名前のトップレベル関数を取り違えることがあります
- モデルかどうかは手がかり（`fromJson`・`fromXml`・`TypeToken`・Retrofit・`@SerializedName` など）で見分けます。`fromJson` などを包んだ独自の関数・クラス（ラッパー）は、ソースがあればその呼び出し元もたどります。ラッパーがライブラリの中にあるもの・`operator fun invoke` のものは見落とします。モデルの値は、関数の引数や戻り値を通ると「値の元がモデル」と分からなくなることがあります
- ほかのプロジェクト（このモジュールを使うアプリ）・コード生成からの呼び出しは分かりません
- `MutableLiveData(x)` のように型引数を推論しているところでは、型を変えると推論も変わり、コンパイルできなくなることがあります。`?` を外したあとは、ビルドして確かめてください
- 不要になった `?.`・`?:`・null との比較は、コンパイラの警告になります。警告をエラーにする設定では、合わせて消してください

## ファイル構成

| ファイル | 内容 |
|---|---|
| `nonnull.py` | 本体（値の判定・出力） |
| `kotlin_source.py` | Kotlin のソースの構文解析（宣言・代入・呼び出し・名前の見える範囲） |
| `template.html` | HTML のテンプレート |
| `test_nonnull.py` | テスト（`python3 -m unittest test_nonnull`） |
| `testdata/sample/` | 判定のケースを集めたダミーのプロジェクト。各行の `expect:` が期待する判定（テストのファイルは `expect-test:`） |
| `testdata/variant-overlay/` | `android-common/testdata/variant-sample/` に重ねて、バリアントのケースを確かめるファイル |
| `testdata/variant-expected.json` | 重ねたプロジェクトの期待結果 |
