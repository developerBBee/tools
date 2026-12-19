# variant-sample のケース

ビルドバリアントで誤検知・見落としが起きやすいケースを、1 つのプロジェクトにまとめたものです。
ツールのテストは、このプロジェクトに対する期待結果を各ツールのディレクトリに置きます
（例: `android-unused-resources/testdata/variant-expected.json`）。

## 構成

- `:app`（`build.gradle.kts`）
  - フレーバー: `tier` = free / paid、`env` = dev / prod / latest
  - ビルドタイプ: debug / release / staging（`initWith(debug)`、`matchingFallbacks += debug`）
  - `missingDimensionStrategy("store", "google")`
  - `paid` のソースセットに独自のディレクトリ `flavors/paid/java`・`flavors/paid/res` を追加
  - バリアント: 2 × 3 × 3 = 18 個（`freeDevDebug` … `paidLatestStaging`）
- `:lib`（`build.gradle`、Groovy）
  - フレーバー: `tier` = free / paid、`store` = google / amazon
  - app のバリアントからは `<tier>Google<Debug|Release>` が使われる（staging は debug にフォールバック）

## ケース

| # | 場所 | ケース | 正しい扱い |
|---|---|---|---|
| 1 | `app/src/old/` | どのソースセットにも登録されていないディレクトリ | ビルドに含まれない（または不明）。ここからの参照だけで「使用中」にしない。ここでの検出は区別して示す |
| 2 | `app/src/latest/` | 名前に "test" を含むフレーバー | 本番のソースセット。テスト扱いにしない |
| 3 | `app/flavors/paid/` | `src/` の外にある独自のソースセットのディレクトリ | paid のソースセットとして扱う |
| 4 | `app/src/{free,paid}/.../SettingsActivity.kt` など | 同じ完全修飾名のクラスがフレーバーごとにある | 別々に残す。同時に存在するバリアントはない |
| 5 | `app/src/paid/res/layout/activity_main.xml` | main のリソースをフレーバーで上書き | paid のバリアントでは paid の宣言だけが有効（main 側の参照は数えない） |
| 6 | `app/src/main/res/layout/item_row.xml` | free と paid の両方で上書きされる main の宣言 | どのバリアントでも使われない。そこからの参照（`legacy_icon`）も使われない |
| 7 | `app/src/debug/` | ビルドタイプのソースセット | debug のバリアントだけ。staging には含まれない（`initWith` はソースセットを引き継がない） |
| 8 | `app/src/staging/` | 独自のビルドタイプ | staging のバリアントだけ |
| 9 | `app/src/freeDevDebug/` | バリアントそのもののソースセット | `freeDevDebug` だけ |
| 10 | `app/src/devRelease/` | 一部の次元のフレーバー + ビルドタイプ | 存在しないソースセット（`freeDevRelease` の組み合わせのソースセットは `freeDev` と `freeDevRelease`）。ビルドに含まれない |
| 11 | `app/src/testFree/`・`testPaid/`・`androidTestDebug/` | バリアント別のテスト | `testFree` は free のバリアントのユニットテストだけ。`androidTestDebug` は debug だけ（`testBuildType` の既定は debug） |
| 12 | `app/src/test/.../CrossVariantTest.kt` | 全バリアント共通のテストが free 専用のクラスを使う | paid のバリアントではコンパイルできない |
| 13 | `app/src/testPaid/.../PaidWrongTest.kt` | paid のテストが free 専用のクラス・メンバーを使う | コンパイルできない |
| 14 | `app/build.gradle.kts` | KTS の引用符付きの設定名 `"testFreeImplementation"(...)` | testFree の依存関係として読む |
| 15 | `lib/src/amazon/` | app が選ばない次元のフレーバー（`missingDimensionStrategy`） | app のどのバリアントにも入らない |
| 16 | `lib/src/debug/` | app の staging から `matchingFallbacks` で使われる | debug と staging のバリアントに入る |
| 17 | `lib/src/{free,paid}/res/values/strings.xml` | ライブラリのフレーバーでの上書き | `lib_tier_label` は全バリアントで使用 |
| 18 | `app/src/old/.../OldScreenActivity.kt` | 登録されていないディレクトリの Activity が main のレイアウトを使う | ビルド外の画面として区別する。`activity_main` の使用元に数えるときも「ビルド外」と分かるようにする |
| 19 | `app/src/{free,paid}/res/layout/activity_settings_*.xml` | `tools:context=".SettingsActivity"`（同じ完全修飾名のクラスがフレーバーごとにある） | free のレイアウトは free の `SettingsActivity` だけ、paid のレイアウトは paid のものだけにつなぐ |

`app/src/devRelease` について: Android Gradle プラグインが作る組み合わせのソースセットは、
すべての次元のフレーバーを並べた名前（`freeDev`）と、それにビルドタイプを付けた名前（`freeDevRelease`）です。
`devRelease` のような一部の次元だけの組み合わせは作られません。
