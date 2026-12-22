# android-common

各ツールが共通で使うモジュールを置くディレクトリです。単体では実行しません。

## android_variants.py

Android プロジェクトのビルドバリアントとソースセットを扱います。

- `build.gradle` / `build.gradle.kts` を正規表現ベースで読み、次を求めます
  - フレーバー（次元つき）・ビルドタイプ・バリアントの一覧
  - ソースセットごとのディレクトリ（`sourceSets` の `srcDir` / `srcDirs` / `setSrcDirs` / `manifest.srcFile`）
  - アプリのバリアントに対応するライブラリのバリアント（`matchingFallbacks`・`missingDimensionStrategy`）
  - `testBuildType`（`androidTest` があるビルドタイプ。既定は debug）
- ファイルのパスが、どのモジュールのどのソースセットに属するか（どのソースセットにも属さないか）を判定します

### 主な関数

| 関数・クラス | 内容 |
|---|---|
| `find_modules(root, excludes)` | `{モジュールの相対ディレクトリ: Module}` |
| `project_variants(modules)` | アプリのモジュールのバリアント（アプリがなければ Android のモジュールすべて）。`{名前: (モジュール, フレーバー, ビルドタイプ)}` |
| `default_variant(modules)` | 既定のバリアント（フレーバーがあれば最初の debug のもの） |
| `plan_variant(modules, name)` | バリアント `name` で各モジュールが使うフレーバー・ビルドタイプ（`ModuleVariant`）。アプリのバリアントでない名前は `VariantError` |
| `variant_plans(modules, selected=None)` | 上の 3 つをまとめたもの。`([(名前, フレーバー, ビルドタイプ, active_source_sets の結果)], notes)`。`selected` で 1 つに絞る（アプリのバリアントでなければ `VariantError`）。バリアントを読み取れなければ `sets` が `None` の仮のバリアント `(すべて)` を 1 つ返す |
| `describe_variant_set(indices, variants)` | バリアントの添字の集合を `free × debug`・`debug/staging` のような短い説明にする（すべてなら `""`、直積で表せなければ名前を並べる） |
| `active_source_sets(modules, plan)` | バリアントに含まれるソースセット（本番・`test`・`androidTest`・`testFixtures`、優先度の低い順） |
| `SourceSetIndex(root, modules).classify(rel)` | ファイルの所属（`SourceLocation`: モジュール・ソースセット・種類）。どのバリアントのソースセットにも属さなければ `source_set` が `None` |
| `SourceSetIndex(root, modules).classify_all(rel)` | `classify` と同じだが、同じディレクトリが複数のソースセットに登録されている（`src/sharedTest` を `test` と `androidTest` の両方に足しているなど）ときに、そのすべての `SourceLocation` を返す |
| `test_kind(name)` / `is_test_source_set(name)` | テスト用のソースセットか（`test`・`androidTest`・`testFixtures` で始まり、続きが大文字のもの。`latest` はテストではない） |
| `describe_variants(modules)` | `--list-variants` 用の行 |
| `find_catalogs(root)` | バージョンカタログ `{アクセサー名: Catalog}`。`*.versions.toml` はファイル名（`gradle/libs.versions.toml` → `libs`）、settings の `versionCatalogs { create("deps") { from(files("…")) } }` はその名前 |
| `parse_catalog(text)` / `Catalog` | `*.versions.toml` の `[libraries]`（`module = ` / `group` と `name` / `"g:a:v"`）と `[bundles]`、`[versions]`。ライブラリのバージョンは `lib_versions`（`version.ref` は `[versions]` で解決。`version = { strictly / require / prefer / ref = … }` も読む） |
| `declared_library(text, catalogs, group, artifact)` | build.gradle(.kts) の本文で、ライブラリを宣言している `{(ソースセット名, 設定の種類)}`（`implementation` → `("main", "implementation")`、`debugImplementation` → `("debug", "implementation")`）。直接の座標・Groovy の `group: …, name: …`・カタログの参照（`libs.x`・`libs.bundles.x`）を読み、コメントの中は数えない |
| `project_dependencies(text)` | 依存している別のモジュール `[(":core", 設定の種類)]`（`project(":core")`。`projects.featureLogin` は `"~featureLogin"`） |
| `dep_source_set(cfg)` / `dep_config_kind(cfg)` | 依存の設定名のソースセット（`testFreeImplementation` → `testFree`）と種類（`implementation` / `api` / `compileOnly` / `runtimeOnly` / `compile`） |
| `build_file(root, rel)` | モジュールの `build.gradle(.kts)` のパス |
| `strip_code(src, kotlin)` | コメントと文字列・文字リテラルを空白にした本文（位置と改行は保つ）。Kotlin の文字列テンプレート `${ }` の中のコード（名前）は残し、中の文字列・コメント・括弧は空白にする |
| `skip_comment(src, i, kotlin)` / `literal_end(src, i, kotlin)` / `template_end(src, j, kotlin)` | コメント・文字列（`"` / `'` / 3 つの `"`）・テンプレート `${ }` の終わりの位置。テンプレートの中の入れ子の文字列・文字・コメントもたどる（`"${m["{"]}"` の `{` を括弧と数えない）。前処理を自分で書くツールも、文字列の終わりはこれで求める |

### 使い方（ツール側）

```python
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
import android_variants as av
```

ツールのディレクトリは、このリポジトリと同じく `android-common/` と同じ階層に置いて実行してください。

### 制限事項

- Gradle のスクリプトは実行せず、文字列として読みます。変数や関数で組み立てた値、`buildSrc`・`build-logic` のプラグインの中で定義したフレーバーやソースセットは読めません（`sourceSets` で読めなかったものは警告に出ます）
- `variantFilter` / `beforeVariants` で無効にしたバリアントも一覧に含まれます
- 依存関係の読み取り（`declared_library`）は、`dependencies { }` の中の宣言を文字列として読みます。`ext` の変数（`deps.timber`）・`buildSrc` の定数・規約プラグインで足した依存・`allprojects { }` で足した依存は読めません
- ライブラリが `implementation project(...)` で依存されているかは見ません。アプリのバリアントでは、すべてのモジュールを対応するバリアントで含めます

## android_reflection.py

リフレクションで使われる可能性があるクラス・名前を集めます。`android-var-to-val` と `android-visibility` が、当たるものを「要確認」にするために使います。
手がかりの種類（`string`・`class`・`model`・`keep`）と見つけられないものは、[`android-visibility` の README](../android-visibility/README.md) の「リフレクションの可能性」にあります。

| 関数・メソッド | 内容 |
|---|---|
| `ReflectionIndex(ignore)` | `ignore` は使わない手がかり（`KINDS` か `all`） |
| `add_source(rel, raw, java, test)` / `add_files(root, excludes)` | Kotlin / Java のファイル / ProGuard の設定と `propertyName` の XML を集める |
| `finish()` | モデルのプロパティの型・継承元をたどり、keep ルールをクラスに当てはめる。`warnings` に注意が入る |
| `class_reasons(name, function)` / `annotation_reasons(name)` / `name_reasons(name, kind)` | クラス・クラスのアノテーション・宣言の名前について、理由の文字列のリスト |
| `is_framework(name)` | `Activity` など、フレームワークが作るクラスを継承しているか（プロジェクトの中の基底クラスをたどる） |

検証用のサンプルは `testdata/reflection-sample/`。行末の `val:` / `vis:` が、各ツールの期待する判定です。

## testdata/variant-sample

バリアントの扱いを確かめるためのダミーのプロジェクトです。誤検知・見落としが起きやすいケースと、その正しい扱いを
[`testdata/variant-sample/CASES.md`](testdata/variant-sample/CASES.md) にまとめています。各ツールのテストで使います。

## ファイル構成

```
android-common/
├── android_variants.py        # バリアントとソースセットの共通モジュール
├── test_android_variants.py   # テスト（python3 -m unittest -v test_android_variants.py）
├── android_reflection.py      # リフレクションの可能性を調べる共通モジュール
├── test_android_reflection.py
├── README.md
├── testdata/reflection-sample/ # リフレクションの検証用サンプル
└── testdata/variant-sample/   # バリアントの検証用サンプル（CASES.md にケースの一覧）
```
