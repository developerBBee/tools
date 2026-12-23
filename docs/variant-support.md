# ビルドバリアントへの対応（ナレッジ）

解析ツールを、Android のビルドバリアント（フレーバー × ビルドタイプ）で誤検知・見落としが出ないようにするための
原則と手順です。`android-unused-resources` をパイロットとして改修した工程をもとにしています。
ほかのツールを改修するときは、この手順とチェックリストに沿って進めてください。

- 共通モジュール: [`android-common/android_variants.py`](../android-common/README.md)
- 検証用サンプル: [`android-common/testdata/variant-sample/`](../android-common/testdata/variant-sample/CASES.md)（ケースの一覧は `CASES.md`）
- 実装例
  - 判定するツール: [`android-unused-resources/unused_resources.py`](../android-unused-resources/unused_resources.py) の `plan_variants`・`judge`
  - 図にするツール: [`android-ui-files/ui_files.py`](../android-ui-files/ui_files.py) の `plan_variants`・`layout_winners`・`build_result`（ビットマスクで全バリアントをまとめて扱う）
  - 依存関係を図にするツール: [`android-depgraph/depgraph.py`](../android-depgraph/depgraph.py) の `plan_masks`・`expand`・`find_cycles`（同じ完全修飾名のクラスをコピーごとのノードにし、循環をバリアントごとに判定する）
  - 一覧にするツール: [`android-code-metrics/code_metrics.py`](../android-code-metrics/code_metrics.py) の `plan_masks`・`variant_totals`（ファイルごとにバリアントを付け、ビルド外を合計から外し、バリアントごとの合計を同じ組み合わせのファイルでまとめて求める）。[`android-deprecation-scan/deprecation_scan.py`](../android-deprecation-scan/deprecation_scan.py) の `ctx_of`・`plan_masks`（`build.gradle` などモジュール単位の設定ファイルを常に有効な `"@build"` にし、ビルド外の検出を件数と `--fail-on` から外す）
  - テストを判定するツール: [`android-stale-tests/stale_tests.py`](../android-stale-tests/stale_tests.py) の `Project.set_masks`・`where_missing`・`dep_status`・`narrow_to_variant`（テストのファイルがコンパイルされるバリアントのマスクと、参照先の宣言があるバリアントのマスクを比べる）

## 1. 原則

| # | 原則 | 理由（実際に起きたこと） |
|---|---|---|
| P1 | **バリアントごとに判定してから合わせる**。全ソースセットを単純に足し合わせて 1 回で判定しない | 足し合わせると、どのバリアントにも存在しない組み合わせで判定してしまう。例: free と paid の両方で上書きされた main の `item_row.xml` の参照で、未使用の `legacy_icon` が「使用中」になった。free の `FeatureGate → UpsellActivity` と paid の `FeatureGate → PremiumHelper` が 1 つのクラスの依存としてつながった |
| P2 | **確実でないものは安全側に倒し、別の区分で見せる**。「未使用」「問題なし」と言い切らない | `src/old` のような登録されていないディレクトリや、Gradle を読み取れずに分からないフレーバーは、ビルドに含まれるか判断できない。含まれるとみなすと見落とし、含まれないとみなすと誤検知になる。unused-resources では「ビルド外からのみ参照」に分けた |
| P3 | **1 つのバリアントを見るときも、ほかのバリアントの結果を添える** | `--variant freeDebug` だけで「未使用」としたリソースが paid で使われていると、削除で paid が壊れる。unused-resources では「ほかのバリアントで使用」に分けた |
| P4 | **ソースセットはパスの文字列ではなく、Gradle の設定から決める** | `src/<名前>/` を見るだけでは、`sourceSets` で追加したディレクトリ（`flavors/paid/java`）を取りこぼし、どのバリアントにも入らない `src/old`・`src/devRelease` を本番扱いしてしまう |
| P5 | **テスト用のソースセットは接頭辞（`test`・`androidTest`・`testFixtures` と、続く大文字）で判定する** | `"test" in name` では、`latest` フレーバーがテスト扱いになり、本番のコードやリソースが消えた・除外された |
| P6 | **同じ名前のもの（同じ完全修飾名のクラス、同じリソース）は、片方を捨てずに、ソースセットを付けて残す** | ui-files は `SettingsActivity` を free と paid で 1 つにまとめ、free 側のファイルが消えて paid のクラスに free のレイアウトがつながった |
| P7 | **バリアント名はアプリのモジュールのものだけを受け付け、ライブラリはアプリのバリアントに合わせる** | `freeDebug`（ライブラリのバリアント名）が警告なしで通り、アプリが存在しない組み合わせで解析された |

## 2. 共通モジュールの使い方

```python
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
import android_variants as av

modules = av.find_modules(root, excludes)            # {モジュールの相対ディレクトリ: Module}
index = av.SourceSetIndex(root, modules)
loc = index.classify(rel)                             # ファイルごとに 1 回
# loc.module / loc.source_set（None ならどのバリアントにも入らない場所）/ loc.is_test / loc.label

for name in av.project_variants(modules):             # アプリのバリアント
    plan = av.plan_variant(modules, name)             # モジュールごとのフレーバー・ビルドタイプ（notes に決められなかったもの）
    sets = av.active_source_sets(modules, plan)       # {モジュール: {"main": [...優先度の低い順], "test": [...], ...}}

# 上の 3 行をまとめたもの（selected で 1 つに絞る。読めなければ sets が None の仮のバリアント 1 つ）
plans, notes = av.variant_plans(modules, selected)    # [(名前, フレーバー, ビルドタイプ, sets)]
av.describe_variant_set([0, 3], plans)                # 「free × debug」のような説明（すべてなら ""）
```

- 判定の単位は「コンテキスト」= (モジュール, ソースセット名) にする。ファイルごとに 1 つ割り当て、どのバリアントにも入らない場所は `"?<ディレクトリ名>"`、`build.gradle` などモジュール単位のファイルは常に有効な `"@build"` にする（unused-resources の `Model.ctx_id`）
- バリアントごとに「有効なコンテキスト → 優先度」を作り、判定する。同じ組み合わせのバリアントは結果をキャッシュする（unused-resources の `judge` の `cache`）
- どのバリアントのコンテキストにもならなかったもの（登録されていない場所、アプリが選ばないライブラリのフレーバー）は、P2 の区分に回す
- `project_variants` が空（Gradle を読めない）のときは、1 つの仮のバリアントにして、警告を出す。判定するツールは登録されているソースセットだけを有効にする（unused-resources）。図・一覧のツールは、Gradle がまったくないプロジェクトでも従来どおり動くように、すべての場所を有効にする（ui-files）
- バリアントの集合はビットマスク（`1 << バリアントの添字`）で持つと、辺の有効範囲（両端と参照元の AND）や、到達の判定（全バリアントをまとめて伝える）が簡単で速い（ui-files の `build_result`）。出力の JSON では、添字のリスト（すべてなら `null`、どれにも入らなければ `[]`）と、説明の文字列（`inLabel`）にする

## 3. ツールの種類ごとの方針

| 種類 | ツール | `--variant` なし（既定） | `--variant` あり |
|---|---|---|---|
| 判定するツール（未使用・壊れている、などと言い切る） | unused-resources、stale-tests | すべてのバリアントをそれぞれ判定して合わせる。一部のバリアントだけで当てはまるものは、そのバリアントを示す | そのバリアントで判定し、ほかのバリアントの結果を添える（P3） |
| 一覧にするツール（1 か所ずつの検出・計測） | deprecation-scan、code-metrics、hotspots、var-to-val、visibility、data-class、hardcoded、nonnull、gson-models | すべてのソースセットを解析し、各行にソースセットと「どのバリアントに入るか」を付ける。どのバリアントにも入らない場所は区別する。合計は二重に数えないか、二重に数えていることを明示する | そのバリアントに入るファイルだけに絞る |
| 図にするツール | depgraph、ui-files、mermaid | ノードはソースセットごとに分けて残す（P6）。辺にはバリアントを付け、循環などの判定はバリアントごとに行う | そのバリアントのソースセットだけで描く（mermaid は常にこちら） |
| 設定を読むツール | codestyle | 対象外 | 対象外 |

run-all では、ツール定義の `variant` を `"required"`（1 つのバリアントが必要）か `"optional"`（既定はすべてのバリアント）にする。
`optional` のツールには、利用者が `--variant` を明示したときだけ渡す。`index.html` の「解析範囲」に、ツールごとにどのバリアントで解析したかを出す。

## 4. 作業手順

1. **基準を記録する**: 変更前のツールで `variant-sample` と既存の `testdata` を解析し、結果を保存しておく（スクラッチパッドなど）。既存のテストがすべて通ることを確かめる
2. **ケースを確かめる**: `CASES.md` の各ケースで、そのツールが正しく扱うべき結果を決める。足りないケースがあれば `variant-sample` に追加し、`CASES.md` と `android-common` のテストを更新する。追加するときは、[公式ドキュメント](https://developer.android.com/build/build-variants)でソースセットの名前と組み合わせを確かめる
3. **ファイルの分類を置き換える**: 独自の `source_set_of`・`is_test_source_set`・`module_of` をやめ、`SourceSetIndex.classify` を使う
4. **判定をバリアントごとにする**: 3 章の方針に沿う。上書き（同じモジュールで優先度の高いソースセットの定義だけが有効）を考える
5. **区分と出力を決める**: 新しい区分を足すときは、HTML・CSV・JSON・サマリーの表示と、README の表をそろえる。CSV の列は末尾に追加する
6. **HTML を確かめる**: Playwright で、幅 1500px・詳細を開いた状態のスクリーンショットを撮り、変更前と比べる。コンソールのエラーがないことも確かめる
7. **README を更新する**: 使い方（`--variant`・`--list-variants`）、判定のしかたの「ビルドバリアント」の節、HTML の操作、制限事項、`android-common/` と同じ階層に置く必要があること
8. **テストを追加する**: `testdata/variant-expected.json`（`variant-sample` の期待結果）との一致、`--variant` の指定、ライブラリだけのバリアント名の拒否、`--list-variants`、Gradle を読めないときの動き、多数のバリアントでの処理時間
9. **run-all を更新する**: ツール定義の `variant` と、解析範囲の表示
10. **確認してコミットする**: 全ツールのテスト、pyflakes、Python 3.8 の文法（`ast.parse(..., feature_version=(3, 8))`）。コミットは `Modify <name>: <内容>`

## 5. チェックリスト

- [ ] `"test" in name` のような部分一致でテストを判定していない（`latest` で確かめる）
- [ ] `src/<名前>/` の文字列ではなく `SourceSetIndex` でソースセットを決めている（`flavors/paid/java` で確かめる）
- [ ] どのバリアントにも入らない場所（`src/old`、`src/devRelease`、`lib/src/amazon`）を区別して表示し、警告に場所を出している
- [ ] 同じ名前のクラス・リソースをソースセットごとに残している（`SettingsActivity`、`activity_main`）
- [ ] 上書きされた定義の中身を、有効な定義として数えていない（`item_row` → `legacy_icon`）
- [ ] ビルドタイプのソースセットを `initWith` で引き継いでいない（staging に `src/debug` を含めない）
- [ ] ライブラリのバリアントを `matchingFallbacks`・`missingDimensionStrategy` で決めている（`lib/src/debug`、`lib/src/google`）
- [ ] テストのソースセットをバリアントに合わせている（`testFree` は free だけ、`androidTest` は `testBuildType` だけ）
- [ ] `--variant` にライブラリだけのバリアント名を指定するとエラーになる（`freeDebug`）。メッセージは「エラー: 」で始め、終了コードは 2（run-all・mermaid を含め全ツールでそろえる）
- [ ] `--variant` を指定しても、ほかのバリアントの結果で「問題なし」になるものを「問題あり」にしていない
- [ ] 合計値（行数・件数）を二重に数えていない、または二重に数えていることを表示している
- [ ] Gradle を読めないプロジェクト（Eclipse ADT 構成、`android {}` のないモジュール）でも動く
- [ ] 18 個以上のバリアントでも数秒で終わる（同じソースセットの組み合わせはキャッシュする）
- [ ] HTML の表の列を増やしすぎていない（スクリーンショットで確かめる）
- [ ] README の制限事項に、読めない Gradle の書き方（`buildSrc`・`build-logic`・`variantFilter`）を書いている

## 6. パイロットでつまずいた点

- **サンプル自体の誤り**: 次元が 2 つあるとき、`src/freeDebug` は Android Gradle プラグインが作るソースセットではない（作られるのは `freeDev` と `freeDevDebug`）。最初はこれを有効なケースとして書いてしまい、共通モジュールのテストで気づいた。ケースを足すときは公式ドキュメントで確かめる
- **バリアントをまたいだ到達**: 「ビルド外からのみ参照」の判定を全バリアント合わせた 1 つのグラフで行うと、free の起点から paid の定義の参照をたどるような、存在しない経路ができる。区分の判定も、バリアントごとに行ってから合わせる
- **状態名の長さ**: 「未使用のリソース・上書きされた定義からのみ参照」のような長い名前や、列を 1 つ足しただけで、HTML の表の定義場所の列が押しつぶされた。状態名は短くし（「使われない定義からのみ参照」）、補足は名前の下や詳細パネルに出す
- **run-all で同じバリアントを全ツールに配ると意味が変わる**: mermaid 用に選んだ既定のバリアント（freeDevDebug）を unused-resources に渡すと、release でだけ使うリソースが「ほかのバリアントで使用」になり、既定の判定（すべてのバリアント）より情報が減る。ツールごとに `required` / `optional` を分けた
- **同じ名前のクラスを残すと、名前の解決が壊れる**（ui-files）: 単純名の索引に free と paid の `SettingsActivity` の両方を入れると、「候補が 1 つなら解決する」処理が曖昧と判断し、コードからの参照がどちらにもつながらなくなっていた（改修前から起きていた）。名前の解決は完全修飾名の単位（代表の 1 つ）で行い、つなぐときに、参照元と同時に存在するコピーに広げる（`copies_for`）
- **HTML で選んだバリアントと `--variant` の結果を一致させる**: HTML でバリアントを選んだときに作り直すツリー・件数は、Python 側の `--variant` の結果と同じでなければならない。`in` で絞った結果と `--variant` の結果を比べるテストを置く（ui-files の `test_html_selection_matches_cli_variant`）
- **`--variant` で絞ってから判定すると、指摘が弱くなる**（stale-tests）: 選んだバリアントだけでマスクを作ると、ほかのフレーバーのクラスがマスク 0 になり、「ビルド外のクラス」とみなされて、重要度が警告に下がった。「どのバリアントにも入らない（ビルド外）」かどうかは、**すべてのバリアントで求めてから**、選んだバリアントに絞る（`narrow_to_variant`）
- **依存の設定名の書き方**（stale-tests）: KTS では `"testFreeImplementation"(libs.mockito)` のように、設定名を文字列で書ける。設定名からソースセット（`testFreeImplementation` → `testFree`）を求め、そのソースセットが入るバリアントでだけ依存があるものとして扱う
- **1 つのディレクトリが複数のソースセットに登録される**（stale-tests）: `src/sharedTest` を `test` と `androidTest` の両方の `srcDirs` に足すのはよくある書き方。`classify` は 1 つしか返さないので、`classify_all` で全部を受け取り、マスクを OR する
- **循環は、合わせたグラフではなくバリアントごとに求める**（depgraph）: ノードをソースセットごとに分けても、パッケージ・モジュール単位にまとめると、free だけの依存（a → b）と paid だけの依存（b → a）が 1 つの循環に見える。依存にバリアントの集合を持たせたまままとめ、バリアントごとに強連結成分を求めて合わせる。一部のバリアントだけの依存の組み合わせが同じバリアントは、結果を使い回す（198 個のバリアントでも速い）
- **ビルド外のノードからの参照先**（depgraph）: ビルド外のファイルはどのバリアントとも重ならないので、「参照元と同時に存在するコピー」の絞り込みが効かず、同じ名前のすべてのコピーにつながった（`lib/src/amazon` の `Store` → `google` の `Store`）。参照元がビルド外のときは、同じ場所（モジュール・ソースセット）のコピーを優先する
- **「ビルド外」と「同時に存在しない」を分ける**（depgraph）: 両端ともビルドに入るのに同じバリアントには入らない依存（`testPaid` から free 専用のクラス）は、ビルド外ではなく、そのままではコンパイルできない参照。説明を分ける
- **合計の意味を決める**（code-metrics）: フレーバーごとの同じ名前のファイルを「二重に数えている」とみなすか、「どちらも保守するコード」とみなすかで、合計の意味が変わる。code-metrics は合計を「保守しているコード全体」と定め、どのバリアントにも入らないファイルだけを外した。そのうえで「一部のバリアントだけのコード行」と「バリアントごとのコード行」を別に出し、どちらの見方もできるようにした
- **比較の数え方が変わる**（code-metrics）: 合計からビルド外を外すと、以前の版の JSON と `--compare` で比べたときに、その分が「減った」ように見える。JSON の `meta.variants` の有無で以前の版かどうかを見分け、注意を表示する。解析したバリアントが違うときも同じ
- **run-all のテストで「対応していないツール」の例にしない**: 対応していないツールを名指しで例にしたテストは、そのツールを改修するたびに壊れた。`TOOLS` の `variant` から対応していないツールを選んで確かめる
- **ソースセットに属さないファイル**（deprecation-scan）: Kotlin・Java・リソースだけでなく `build.gradle`・`gradle.properties`・`libs.versions.toml` も検査するツールでは、これらがソースセットに属さないため、そのままでは「ビルド外」になる。モジュール単位の設定ファイルは、種類で見分けて常に有効なコンテキスト（`"@build"`）にする。`--exclude-tests` でも除外しない
- **すべてのファイルの所属を期待結果で確かめる**（deprecation-scan）: 検出のあるファイルだけを出力するツールは、`variant-sample` の検出が少なく、所属の誤りに気づきにくい。テストでは、どのファイルにも 1 件だけ当たるルール（`\A[\s\S]`）を足して、検査したすべてのファイルのソースセットとバリアントを期待結果と比べる
- **順位を付けるツールで、HTML の選択と `--variant` をそろえる**（hotspots）: 1 つのバリアントに絞ると、順位とスコアの 100 の基準が変わる。HTML でバリアントを選んだときは、絞ったファイルだけで順位を付け直す（`applyRanks`）。並べ方（スコア・変更の数・パス）を Python と同じにし、パスの比べ方も `localeCompare` ではなく文字コード順にする。ビルド外のファイルは除外せずに順位の最後に回し、スコアの 100 はビルドに入るファイルで決める
- **入力の JSON のバリアントをそろえる**（hotspots）: `--metrics` に渡す code-metrics の JSON を `--variant` 付きで作ると、ほかのバリアントのファイルが JSON になく、複雑さが空欄になる。JSON の `meta.variant` と今回のバリアントを比べて警告する
- **判定に使う範囲と表示の範囲を分ける**（var-to-val）: 「再代入がない」は、ほかのバリアントで代入されると成り立たない（main のプロパティを free のコードだけが代入する）。再代入は常にすべてのバリアントで探し、宣言のファイルと代入のファイルが同じバリアントに入りうるときだけ数える（ビルド外の代入は安全側に数える）。`--variant` は表示の絞り込みにして、HTML の選択と結果をそろえた。variant-sample には `var` がないので、ほかのツールの期待結果を変えないよう、ケースのファイルを `testdata/variant-overlay/` に置いてテストの中で重ねた
- **参照を数える範囲もバリアントで決める**（visibility）: 「クラスの外から参照がない」も、ほかのバリアントのコードからの参照で成り立たなくなる。var-to-val と同じく、参照は常にすべてのバリアントで探し、宣言と参照のファイルが同じバリアントに入りうるときだけ数える。free と paid の同じ名前のクラスでは、free のコードからの参照を paid のクラスに数えないので、paid のクラスの中だけで使うメンバーは paid では `private` にできる。`testPaid` からの参照も、free だけのクラスには数えない
- **既存の結果を変えない**: パイロットでは、既存の `testdata/sample` の判定がすべて変更前と同じであることを確かめてから、新しい区分を足した。mermaid は共通モジュールに移したあと、既存サンプルの出力が変更前と同じであることを比べた

## 7. ほかのツールへの展開

最初の確認（バリアントの観点での点検）で見つかった問題と、直す方針です。1 ツールずつ、この文書の手順で進めます。

| 順 | ツール | 見つかった問題 | 方針 |
|---|---|---|---|
| 1 | ui-files（**完了**） | 同じ完全修飾名のクラスを `by_fqn` で上書きし、片方のファイルが消える。上書きしたレイアウトのソースセットが表示されない | クラスをソースセットごとに残す（P6）。レイアウトの定義にソースセットを表示し、どのバリアントで使われるかを付ける。`--variant`・HTML のバリアント選択・「ビルド外」の欄を追加。run-all は `optional` |
| 2 | stale-tests（**完了**） | KTS の `"testFreeImplementation"(...)` を読めず「依存がない」と誤検知。`src/` の外の独自ディレクトリを読まない。`testPaid` から free 専用のクラスを使うテストを見逃す | 依存の設定名からソースセットを求め、バリアントごとの依存として扱う。`sourceSets` で追加したディレクトリ（`src/` の外を含む）を読む。テストのファイルごとにコンパイルされるバリアントを求め、クラス・メンバー・依存をそのバリアントで解決し、一部のバリアントだけの指摘にバリアントを付ける。「ビルドに含まれないテスト」のルール、`--variant`・HTML のバリアント選択を追加。run-all は `optional` |
| 3 | depgraph（**完了**） | 同じ完全修飾名のクラスを 1 つのノードにまとめ、存在しない依存の経路や循環ができる | 同じ完全修飾名のクラスをソースセットごとのノードにし、参照は参照元と同じバリアントに入るコピーにつなぐ。ノード・依存にバリアントを付け、循環はバリアントごとに判定して合わせる（HTML のパッケージ・モジュール単位でも）。`--include-tests` のテストの判定を接頭辞に直す（`latest` が消えていた）。`--variant`・HTML のバリアント選択・「ビルド外」の表示を追加。run-all は `optional` |
| 4 | code-metrics（**完了**） | フレーバーごとの同じファイルを二重に数える。`--exclude-tests` で `latest` が抜ける | テストの判定を接頭辞に直す。ファイルごとにソースセットとバリアントを付け、ビルド外のファイルを合計から外して別に示す。フレーバーごとの同じ名前のファイルはどちらも数え、「一部のバリアントだけ」のコード行とバリアントごとのコード行（`variantTotals`）を出す。`--variant`・HTML のバリアント選択・「ビルド外」の印を追加。`--compare` で数え方の違いを知らせる。run-all は `optional` |
| 5 | deprecation-scan（**完了**） | `--exclude-tests` で `latest` が抜ける。ビルドに入らない `src/old` の検出が混ざる | テストの判定を接頭辞に直す。検出ごとにソースセットとバリアントを付け、どのバリアントにも入らない場所の検出は件数・`--fail-on` から外して「ビルド外」として別に数える。`build.gradle`・`gradle.properties`・`libs.versions.toml` は常に有効。`--variant`・HTML のバリアント選択・「ビルド外の検出も表示」を追加。`--compare` で数え方の違いを知らせる。run-all は `optional` |
| 6 | hotspots（**完了**） | `--exclude-tests` で `latest` が抜ける | テストの判定を接頭辞に直す。ファイルごとにソースセットとバリアントを付け、どのバリアントにも入らない場所のファイルは順位の最後に回す（スコアの 100 もビルドに入るファイルで決める）。変更の結合に、2 つのファイルが同じバリアントに入るか（`coexist`）を付ける。`--variant`・HTML のバリアント選択（順位を付け直す）・「ビルド外のファイルも表示」を追加。`--metrics` の JSON とバリアントが違うと警告。run-all は `optional` |

## 8. 最終確認（全ツール）

6 ツールの改修のあと、全ツールを `variant-sample` に対してまとめて確かめた結果です。確かめるときは、各ツールのテストに加えて、次の観点で CLI を実行します。

| 観点 | unused-resources | ui-files | stale-tests | depgraph | code-metrics | deprecation-scan | hotspots | mermaid |
|---|---|---|---|---|---|---|---|---|
| ソースセットの判定に `android-common` を使う | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| `latest` をテスト扱いしない | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| ビルド外を区別して示す | ○ | ○ | ○ | ○ | ○ | ○ | ○ | 対象外（1 つのバリアントで描く） |
| `--variant`・`--list-variants`、ライブラリのバリアント名の拒否（終了コード 2） | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| HTML の選択と `--variant` の結果が同じ（テストあり） | ○ | ○ | ○ | ○ | ○ | ○ | ○ | 対象外 |
| 期待結果（`testdata/variant-expected.json`） | ○ | ○ | ○ | ○ | ○ | ○ | ○ | テストの中で確かめる |
| Gradle を読めないプロジェクトで動く | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| 198 個のバリアントで 1 秒以内 | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| run-all の `variant` | optional | optional | optional | optional | optional | optional | optional | required |

最終確認で直したもの: unused-resources に HTML の選択と `--variant` を比べるテストを追加。mermaid と run-all のバリアント名の誤りを「エラー: 」・終了コード 2 にそろえた。stale-tests の登録されていないディレクトリのテストの推定を、接頭辞の規則にそろえた（`src/testdata` をテストとみなしていた）。

## 根拠（公式ドキュメント）

- ソースセットのディレクトリ、組み合わせ（`freeDev`・`freeDevDebug`）、優先順位: [ビルド バリアントを設定する](https://developer.android.com/build/build-variants)
- リソースの上書き（マージ）: [アプリリソースを追加する](https://developer.android.com/studio/write/add-resources)
- バリアント別の依存関係、ライブラリとのバリアントの対応（`matchingFallbacks`・`missingDimensionStrategy`）: [ビルド依存関係を追加する](https://developer.android.com/build/dependencies)
- `androidTest` が使うビルドタイプ（`testBuildType`）: [高度なテスト設定](https://developer.android.com/studio/test/advanced-test-setup)
