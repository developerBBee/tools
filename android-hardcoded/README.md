# android-hardcoded

コードに直接書かれた**文字列（ハードコードされた文字列）**と**数値（マジックナンバー）**を検出し、ローカルで開ける**単一の HTML**（と CSV / JSON）に一覧化する静的解析ツールです。

- **Python 3.8 以上の標準ライブラリ**だけで動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。HTML は JS / CSS を埋め込んだ単一ファイルで、外部リソースを読み込みません
- 対象プロジェクトのファイルは読むだけで、書き換えません

画面に出る文字列は、コードやレイアウトに直接書かず、文字列リソースにすることが推奨されています（[文字列リソース](https://developer.android.com/guide/topics/resources/string-resource)、[アプリをローカライズする](https://developer.android.com/guide/topics/resources/localization)）。翻訳漏れなど、多言語の点検はしません。

> **出力の扱い**: HTML・CSV・JSON には、対象のコードの行と文字列がそのまま入ります。直接書かれたパスワードや API キーがあれば、それも入ります。共有する相手と置き場所は、ソースコードと同じように扱ってください。

## 使い方

```sh
python3 android-hardcoded/hardcoded.py /path/to/AndroidProject
open hardcoded.html   # macOS の場合
```

```sh
# CSV・JSON も出力
python3 android-hardcoded/hardcoded.py /path/to/AndroidProject --csv hardcoded.csv --json hardcoded.json

# 前回の JSON と比べる
python3 android-hardcoded/hardcoded.py /path/to/AndroidProject --json now.json --compare last.json

# 数値だけ。2 と 100 は検出しない
python3 android-hardcoded/hardcoded.py /path/to/AndroidProject --only numbers --ignore-number 2 --ignore-number 100

# 独自の関数 showBanner(context, "…") の 2 番目の引数を「画面に出る文字列」にする
python3 android-hardcoded/hardcoded.py /path/to/AndroidProject --ui-call showBanner:1
```

`android-common/` と同じ階層に置いてください（ビルドバリアントの解析に `android-common/android_variants.py` を使います）。

| オプション | 説明 |
|---|---|
| `project` | Android プロジェクトのルートディレクトリ |
| `-o, --output` | 出力 HTML（既定: `hardcoded.html`） |
| `--csv PATH` | 検出結果を CSV（BOM 付き UTF-8）でも出力します |
| `--json PATH` | 検出結果を JSON でも出力します（`--compare` の入力に使えます） |
| `--compare JSON` | 前回の `--json` の出力と比べて、判定ごとの増減と、解消・新規の件数を表示します |
| `--only strings\|numbers` | 文字列だけ・数値だけを検出します（既定: 両方） |
| `--ui-call NAME[:N]` | 渡した文字列が画面に出る独自の関数。N は 0 から数えた引数の位置です（既定 0。`0,1` のように複数も可）。複数指定できます |
| `--ignore-number N` | 0・1・-1 のほかに検出しない数値。負の数は `--ignore-number=-2` と書きます。複数指定できます |
| `--include-tests` | テスト用のソースセット（`test`・`androidTest`・`testFixtures` で始まるもの）も検出します。既定は検出しません |
| `--exclude GLOB` | 除外するパス（ルートからの相対パスの glob）。複数指定できます |
| `--variant NAME` | このビルドバリアントに入るファイルだけを対象にします。名前が違うと「エラー: 」で終了コード 2 |
| `--list-variants` | ビルドバリアントの一覧を表示して終了します |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `-q, --quiet` | 進捗とサマリーを表示しません |

## 判定

### 対象

- Kotlin（`*.kt`）と Java（`*.java`）の文字列・数値のリテラル
- XML（`res/layout`・`res/menu`・`res/xml`・`res/navigation` と `AndroidManifest.xml`）の、画面に出る属性（`text`・`hint`・`title`・`contentDescription`・`label`・`summary` など）に直接書いた文字列。`tools:` の属性と、`@string/…`・`?attr/…` は対象外です。データバインディングの式（`@{…}`）は、中の文字列だけを見ます

### 区分

| 区分 | 条件 | 直し方 |
|---|---|---|
| `画面に出る文字列` | `setText`・`setTitle`・`Toast.makeText`・`Snackbar.make`・Compose の `Text` などに直接渡す文字列、`view.text = "…"` のような画面に出るプロパティへの代入、XML の属性 | 文字列リソースに移す |
| `要確認の文字列` | 上に当たらない、日本語を含む文字列（ログ・例外・アノテーションを除く） | 画面に出るなら文字列リソース、値として使うなら定数にする |
| `その他の文字列` | 残りの文字列（引数・ログ・例外・キー・比較など） | 同じ値を複数の場所で使っているなら定数にする |
| `マジックナンバー` | 条件・計算・添字・名前のない引数・戻り値などの数値 | 意味の分かる名前の定数にする |
| `参考の数値` | 名前や単位で意味が分かる数値: 名前付き引数（`timeout = 3000`）、変数の初期値（`val size = 32`）、`16.dp`・`14.sp`・`5.seconds`・`Duration.ofMinutes(15)`、enum の定数の引数 | 急いで直す必要はない |

各検出には**用途**（画面・ログ・例外・キー・条件・計算・引数など）を付けます。ログや例外を見ないときは、用途で絞り込めます。

### 検出しないもの

件数はサマリーと HTML の「検出しなかったもの」に出します。

- **変数・定数に入れた文字列**: `val x = "…"`、`const val`、`static final`、引数の既定値、宣言した変数への代入、`view.tag = "…"` のような画面に出ないプロパティへの代入。変数に入れずに**引数へ直接書いた文字列**は検出します（`val x = foo("…")` の `"…"` も引数です）
- 空の文字列と、`"$name"` のように変数だけの文字列
- 数値の 0・1・-1
- 定数の宣言（`const val`・`static final`）の数値、アノテーションの引数の数値、`hashCode()` の中の数値

### 除外のコメント

そのままにすると決めたものは、コメントで一覧から外せます。その行の検出をすべて外します。

```kotlin
track("screen_open") // hardcoded:ignore

// hardcoded:ignore-next-line
delay(300)
```

XML では `<!-- hardcoded:ignore -->` を同じ行のタグの後ろに書きます。タグの途中には書けないので、属性ごとに改行したタグでは、最後の行の属性だけに効きます。

## ビルドバリアント

- 各ファイルに、入るバリアント（`paid のみ` など）を付けます。どのバリアントにも入らない場所（登録されていない `src/old` など）の検出は「ビルド外」として件数に含めず、分けて示します
- `--variant` を指定すると、そのバリアントに入るファイルだけを対象にします。HTML でバリアントを選んだ結果は `--variant` の結果と同じです
- Gradle を読めないプロジェクトでは、すべてのファイルを対象にします

## HTML の操作

- 上のカード: 区分ごとの件数。クリックで表示を切り替えます。`--compare` のときは前回との差も出します（絞り込みをしていないとき）
- タブ: 一覧、**値別**（同じ値がいくつあるか。定数にまとめる候補を探せます）、ファイル別、モジュール別。見出しのクリックで並べ替えます
- 左の絞り込み: 検索、種類（文字列・数値）、用途、モジュール、ソースセット、ビルドバリアント、ビルド外も表示
- 行をクリックすると、詳細（直し方・除外のコメント）を右に表示します
- 「CSV」で、現在の絞り込みの結果を書き出します

## 出力

- CSV の列: `status, use, value, module, sourceSet, file, line, container, code, note, variants`（列を足すときは末尾に足します）
- JSON: `meta`（`tool`・件数 `counts`・検出しなかった件数 `skipped`・`variants` など）と `findings`（CSV と同じ項目と、入るバリアントの一覧 `in`（すべてなら `null`）・`column`・`kind`）
- `android-run-all` でまとめて実行し、`android-report` の改善項目に「画面に出る文字列の直書き」（優先度「中」）と「マジックナンバー」（「低」）が載ります。ほかの区分は載せません

## 制限事項

- 括弧の対応と名前による軽量な解析です。型を解決しないため、画面に出るかどうかは**関数・プロパティの名前**で決めます。独自の関数は `--ui-call` で足してください。画面と関係のない `setTitle("…")` や `x.text = "…"` も「画面に出る文字列」になります
- 変数に入れてから画面に出す文字列（`val msg = "保存しました"; toast(msg)`）は検出しません
- `title = "…"` のように受け手のない代入は、同じファイルで `val` / `var` として宣言した名前なら変数、そうでなければプロパティ（`apply { }` の中など）とみなします
- `"a" + "b"` は 2 件に数えます。Kotlin の `'a'`・Java の `'a'`（文字のリテラル）は検出しません
- URL・IP アドレス・API キーなどを見分ける専用の区分はありません。XML の寸法・色の直書きも検出しません
- 生成されたコードがソースのディレクトリにあると検出します。`--exclude` で外してください
- ビルドバリアントの解析は `android-common` によります。`buildSrc`・`build-logic` の規約プラグインや `variantFilter`・`androidComponents { beforeVariants }` などで決めるバリアントは読めません

## ファイル構成

| ファイル | 内容 |
|---|---|
| `hardcoded.py` | 本体 |
| `template.html` | HTML のテンプレート（データを埋め込んで出力します） |
| `test_hardcoded.py` | テスト（`python3 -m unittest test_hardcoded`） |
| `testdata/sample/` | 判定のケースを集めたダミーのプロジェクト。行末の `expect:` が期待する「区分/用途」 |
| `testdata/variant-overlay/` | `android-common/testdata/variant-sample/` に重ねて、バリアントのケースを確かめるファイル |
| `testdata/variant-expected.json` | 重ねたプロジェクトの期待結果 |
