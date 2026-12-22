# ツール開発の手引き（ナレッジ）

このリポジトリでツールを作る・直すときの進め方と、これまでの作業でつまずいた点です。
ビルドバリアントに関することは [`variant-support.md`](variant-support.md) にあります。

## 1. 進め方

1. **基準を記録する**: 変更前のツールで、既存の `testdata` と `android-common/testdata/variant-sample/` を解析し、JSON をスクラッチパッドに保存しておく。変更後に比べて、意図した差だけが出ていることを確かめる（「既存サンプルの結果は変わらない」を確かめてから新しい区分を足す）
2. **ダミーのサンプルで確かめる**: 対象プロジェクトのコードは使わない。足りないケースは、ツールの `testdata/` か `variant-sample` に追加する。Android の仕様に関わるケースは、公式ドキュメントで確かめてから書く
3. **期待結果をファイルに置く**: 検出のあるファイルだけを出すツールは、サンプルの検出が少なく誤りに気づきにくい。すべての対象ファイルに 1 件だけ当たるルールなどを足して、全ファイルの所属を期待結果と比べる（deprecation-scan の `ANY_FILE_RULE`）
4. **作業単位ごとにコミットして push する**: 1 ツール 1 コミットが目安。コミットメッセージは `Add tool: <name>` / `Modify <name>: <内容>`
5. **自動レビュー**: push の 10 分後に 1 回だけ、PR のレビュー・コメント・チェックを確認する（繰り返し確認しない）。指摘があれば対応・返信する
6. **報告**: 作業後の報告の最後に PR のリンクを付ける。Android の仕様の説明には公式ドキュメントのリンクを添える

## 2. 確認のコマンド（コミット前に毎回）

```sh
# 全ツールのテスト
for d in android-*/; do ls $d/test_*.py >/dev/null 2>&1 || continue; (cd $d && python3 -m unittest discover -p 'test_*.py' 2>&1 | tail -1); done

# Python 3.8 の文法（3.9 以降の構文を使っていないか）
python3 -c "import ast,glob; [ast.parse(open(p).read(), feature_version=(3,8)) for p in glob.glob('android-*/*.py')+glob.glob('android-*/testdata/*.py')]"

# pyflakes（未使用の import など。標準ライブラリではないので、スクラッチパッドに入れて使う）
pip install --target <scratchpad>/pf pyflakes && PYTHONPATH=<scratchpad>/pf python3 -m pyflakes android-*/*.py

# run-all を通しで（hotspots を動かすには git リポジトリが必要。variant-sample を git の外にコピーし、git init して履歴を付ける）
python3 android-run-all/run_all.py <サンプル> -y --output-root <scratchpad>/out
```

- **Python 3.8 での実行**: 文法のチェックだけでは、3.9 以降の標準ライブラリの API（`str.removeprefix` など）を見落とす。`uv python install 3.8` で 3.8 を入れ（この環境では uv が使える）、全テストと run-all を 3.8 で実行する。run-all は各ツールを同じ Python で起動するので、run-all を 3.8 で動かせば全ツールを 3.8 で通しで確かめられる
- **HTML**: Playwright（`require('playwright')`、インストール不要）で、幅 1500px のスクリーンショットを撮り、コンソールのエラーがないこと・絞り込みの操作で件数が変わることを確かめる

## 3. ツールの作りの約束

### CLI

- 引数の誤り（存在しないバリアント名など）は、メッセージを「エラー: 」で始めて標準エラーに出し、終了コード 2 にする。run-all もこれにそろえる
- 解析結果の判定による終了コード（`--fail-on` など）は 1
- `-q` で進捗とサマリーを止める。対話がある場合は `-y` で省略できるようにする

### 出力

- CSV は BOM 付き UTF-8（Excel でそのまま開ける）。列を足すときは**末尾に**足す（既存の列の位置を変えない）
- JSON の `meta.tool` にツール名を入れ、`--compare` で別のツールの JSON を受け付けない
- 数え方を変えたときは、以前の版の JSON と `--compare` で比べたときに注意を出す（JSON の `meta` に新しいキーがあるかで以前の版を見分ける。code-metrics・deprecation-scan の `compare_notes`）
- HTML は単一ファイル。データは `/*__XXX_DATA__*/null` の位置に JSON で埋め込み、`</` と `<!--` をエスケープする
- HTML の絞り込みの結果は、CLI の同じ指定の結果と一致させ、それをテストで確かめる（例: HTML のバリアントの選択 = `--variant`。順位を付けるツールは、HTML 側でも同じ並べ方で付け直す。パスの比較は `localeCompare` ではなく文字コード順）

### run-all

- 新しいツールは `android-run-all/run_all.py` の `TOOLS` に追加する（`exclude_tests`・`variant`・`compare` などの設定）
- run-all の結果を集計する `android-report` は、各ツールの JSON の形に依存する。ツールの JSON（区分の名前・`variants` の「ビルド外」・`meta.counts` など）を変えたら、`android-report/test_report.py` も通す。report の件数は各ツールの合計と一致することをテストで確かめている（`check_consistency`）
- run-all のテストで、特定のツールを「対応していないツールの例」として名指ししない（そのツールを改修したときに壊れる）。`TOOLS` の設定から選ぶ

### テスト

- テストは標準ライブラリの `unittest` だけで書く
- ダミーの git リポジトリが必要なテストは、日時と作者を固定してコミットする（`android-hotspots/testdata/make_sample_repo.py`）
- 18 個以上のバリアント・数百ファイルで数秒以内に終わることを確かめるテストを置く

## 4. つまずいた点

- **`android-common/testdata/variant-sample` は、このリポジトリの git の中にある**。「git リポジトリでない場合」を確かめるつもりで使うと、実際には git の中として動く。git の有無を確かめるときは、スクラッチパッドにコピーしてから使う
- **CLI の動作確認で、出力ファイルを使い回さない**。複数の指定で同じ JSON に書くと、最後の実行の結果を読んで判断を誤る（`--variant` 付きの結果を「すべてのバリアント」の結果と取り違えた）
- **代入の「形」だけでなく、置かれる場所との組み合わせを確かめる**（var-to-val）: `this.x = …`・`x++`・`private set` は単独では正しく判定できていたが、companion の `private` への外側のクラスからの代入、`if (c) ++x`、`= {}` の既定値を持つコンストラクタの後のクラス本体、同じ名前のプロパティを持つクラスの中の `apply { x = … }` で、再代入を見落としていた（`val にできる` の誤検知になり、`android-refactor` が書き換えるとコンパイルできなくなる）。`testdata/sample` の `Reassigned.kt` に「検出してはいけない」ケースと「検出し続ける」ケースを並べている
- **型を変える提案は、本物のコンパイラで確かめる**（nonnull）: 検出どおりに `?` を外したサンプルを `kotlinc` でコンパイルし、「NonNull にできる」だけを当てたときにエラーが出ないことを確かめた（コンパイラは [GitHub のリリース](https://github.com/JetBrains/kotlin/releases)から取れる。Gson などはスクラッチパッドに空のスタブを置く）。`when` の枝の `if (x == null) return` に続く `else ->` を `if` の `else` と取り違えた誤りは、これで分かった
- **`val` にしたフィールドへのリフレクションの書き込みは、すぐには壊れない**（Kotlin 2.0.21・Gson 2.11.0 を JVM で確かめた）: 通常のクラスの final フィールドには `setAccessible(true)` のあと書き込め、Gson の読み書きも変わらない。壊れるのは、static final（`object`・companion）への書き込みと、`getMethod` で getter / setter・関数を呼ぶもの（`private` にするとなくなる・public でなくなる）
- **ライブラリの動きは、公式の説明だけで決めず、本物で確かめる**（gson-models）: Gson の「引数なしのコンストラクタがないと既定値が使われない」「`by lazy` は `$delegate` のフィールドとして読み書きされる」「関数の中のクラスの扱いはバージョンで違う」は、Gson を JVM で動かして確かめた。サンプルを `kotlinc` でコンパイルし、検出の「項目がないと null」と、実際に `{}` を読ませた結果を突き合わせた（jar は `repo1.maven.org` が 429 を返すとき、`maven-central.storage-download.googleapis.com` から取れる）
- **作り込みに使っていない書き方のコードでも確かめる**（gson-models）: 自分のサンプルに合わせただけでは見落としに気づけない。よくある書き方を並べた別のコード（34 クラス）で、見落としと誤検出を数えた。性能用の大きなダミーからも、`val v = gson.fromJson(…)` のあとの `toJson(v)` を追えていないことが分かった
- **使っている側のバリアントを伝えながらたどる**（gson-models）: main のクラスを free のコードだけが使うとき、そのフィールドの型を「main と同時に入りうるクラス」で探すと、paid の同じ名前のクラスまで対象になった。たどる途中のマスクは、使っている側とファイルの AND にする
- **正規表現の `search` を `\Z` で終える形で長い文字列に使わない**（android_reflection）: 宣言ごとに前の 2,000 文字を先頭から試すため、全体の時間の大半を占めた。後ろから 1 文字ずつたどる
- **ツールごとに終了コードやメッセージの形がずれやすい**。新しいツールを足したら、全ツールで同じ指定（存在しないバリアント名など）を試して比べる
- **共通モジュールに移した処理と同じ判定を、ツールの中に残さない**。stale-tests は、登録されていないディレクトリのテストの推定だけ独自の判定（`lower().startswith("test")`）が残っていて、`src/testdata` をテストとみなしていた
- **名前で参照を探すツールは「同じ名前の宣言 × 出現」で遅くなる**（visibility）: 宣言ごとにその名前のすべての出現をたどると、同じ名前のメンバーを持つクラスが多いプロジェクト（2,000 ファイル）で 100 秒を超えた。出現ごとの結び付け（ローカル・どのクラスのメンバーか）を 1 回だけ求めて覚え、ほかのファイルから数えうる出現だけを名前ごとに分けておき、出さないと決まった時点で探索を打ち切る（11 秒）。生成した大きなダミーで時間を測ってから仕上げる
- **文字列テンプレートの `$name` も参照になる**（visibility）: var-to-val の `clean_source` は `"$name"` を空白にする（代入にはならないため）。参照を数えるツールで同じ処理を使うと、テンプレートの中だけで使う宣言を「参照が見つからない」にしてしまう。前処理をほかのツールから写すときは、そのツールの目的に合うかを確かめる
- **JSON の `findings` に項目を足すと、CSV にも出てしまう**（var-to-val・visibility に android-refactor 向けの `column`・`setter` を足したとき）: `write_csv` は `readable_findings` のすべての値を書き、見出し（`CSV_COLUMNS`）にない値が行の末尾に付いた。JSON だけに出す項目は `write_csv` で外す（`OutputTest` の列のテストで気づける）
- **書き換えるツールは、差分を `git apply` で当てた結果と `--apply` の結果が同じかを確かめる**（android-refactor）: 差分の本文から BOM を落としていたため、BOM 付きのファイルだけ `git apply` が失敗した（git はバイトで比べる）。CRLF・BOM・最後の改行なしのファイルをサンプルに入れて、両方の結果を比べるテストを置く
- **前処理で空白にした文字列リテラルは、数えると消える**（stale-tests の引数の判定）: `tokenize` は文字列を空白にするので、`User("1", "a")` の引数を `,` で分けると空の部分になり、0 個と数えてしまった。引数を数えるときは、文字列の位置を記録しておき、そこを埋めた本文を使う（`fill_literals`）。既存のサンプルの結果が変わらないことだけでなく、新しい判定が「当たるべきでないもの」に当たっていないかを、正しい呼び出しを並べたサンプルで確かめる
- **文字列テンプレートの中の文字列に `{` `}` があると、括弧の対応がずれる**（add-log）: `"${map["{"]}"` の `${ }` の中の `"{"` を、テンプレートの括弧として数えていた。ずれた `{` が閉じないため、それより後ろの関数がすべてローカル関数とみなされ、ファイルの関数すべてにログが付かなかった。`${ }` の中は、文字列・文字・コメントを入れ子にたどって飛ばす。前処理のあとで `{` と `}` の数が合わないファイルは、警告に出す。同じずれは共通モジュールの `strip_code`（と、その写しの depgraph・mermaid）、stale-tests・ui-files・unused-resources の前処理にもあった。文字列の終わりは共通モジュールの `literal_end` / `template_end` で求めるようにそろえた（写しは共通モジュールを呼ぶ形にした）。前処理を新しく書くときは、自分で文字列の終わりを探さず、これを使う。確かめるときは、各ツールのテストの `NESTED_TEMPLATE_SRC` のような本文で `{` と `}` の数を数える
