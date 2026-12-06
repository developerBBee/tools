# android-deprecation-scan

Android プロジェクトの非推奨 API や古い書き方を検出し、ブラウザでローカルに開ける単一 HTML のレポートを出力するツールです。CSV と JSON でも出力できます。

- **Python 3.8 以上の標準ライブラリだけ**で動きます（pip install やビルドは不要です）
- **ネットワーク通信をしません**。出力される HTML も、外部 CDN やネット接続を使いません（JS と CSS は HTML に埋め込み済みです）
- 対象プロジェクトのファイルは読むだけで、書き換えません
- コンパイルせず、正規表現ベースのルールで軽量に解析します

## 使い方

```sh
python3 deprecation_scan.py /path/to/AndroidProject -o report.html
open report.html   # macOS の場合
```

改善の進み具合を追う場合は、JSON を保存しておき、次回の実行時に `--compare` で比べます。

```sh
python3 deprecation_scan.py /path/to/AndroidProject -o report.html --json scan-2026-12.json
# …移行作業…
python3 deprecation_scan.py /path/to/AndroidProject -o report.html --json scan-2027-01.json --compare scan-2026-12.json
```

| オプション | 説明 |
|---|---|
| `-o, --output` | 出力する HTML のパス（既定: `deprecation-report.html`） |
| `--csv PATH` | 検出結果を CSV でも出力します（BOM 付き UTF-8 なので Excel でそのまま開けます） |
| `--json PATH` | 検出結果を JSON でも出力します（`--compare` の入力に使えます） |
| `--compare JSON` | 前回の `--json` の出力と比べて、ルールごとの増減を表示します（ターミナルと HTML の両方） |
| `--rules JSON` | 追加のルールファイルを読み込みます。同じ id のルールは上書きします。複数指定できます |
| `--disable ID` | 指定したルールを無効にします（カンマ区切りも可）。複数指定できます |
| `--min-severity` | この重要度以上のルールだけを使います（`high` / `medium` / `low` / `info`。既定: `info` = すべて） |
| `--exclude-tests` | `src/test`, `src/androidTest` などのテスト用ソースセットを除外します（既定では含めます） |
| `--exclude GLOB` | 除外するパスを、ルートからの相対パスの glob で指定します。複数指定できます（例: `--exclude '*/legacy/*'`） |
| `--fail-on SEVERITY` | この重要度以上の検出があれば、終了コード 1 を返します（CI 用。例: `--fail-on high`） |
| `--title` | HTML に表示するタイトル（既定: ルートディレクトリ名） |
| `--list-rules` | 有効なルールの一覧を表示して終了します |
| `-q` | 進捗とサマリーの表示を抑制します |

## 解析対象

| 種類 | ファイル |
|---|---|
| Kotlin / Java | `*.kt` / `*.java` |
| Gradle | `*.gradle` / `*.gradle.kts`（Groovy DSL と Kotlin DSL） |
| Version Catalog | `*.versions.toml` |
| gradle.properties | `gradle.properties` |
| AndroidManifest | `AndroidManifest.xml` |
| res の XML | `res/` 配下の `*.xml`（レイアウト・テーマなど） |

- 以下は対象外です
  - `build/`, `out/`, `generated/`, `intermediates/` などの生成物（`src/` の外にあるもの）
  - `.gradle/`, `.idea/`, `.git/` など
- コメントの中は検出しません。Kotlin / Java では、文字列リテラルの中も検出しません（Gradle / toml / XML の文字列は依存の指定などに使うので対象です）
- モジュールは、`build.gradle(.kts)` がある最も近い親ディレクトリで判定します（例: `:core:data`）

## 重要度

| 重要度 | 意味 |
|---|---|
| 高 | 削除済み・サポート終了。ビルドや動作に影響するため、移行が必須 |
| 中 | 非推奨。将来の削除や動作の変化に備えて移行する |
| 低 | 非推奨だが影響は小さい。機械的に置き換えやすい |
| 情報 | 非推奨ではないが、現在は推奨されない書き方（findViewById、ListView、kapt など） |

## 主なルール

全 83 件です。一覧は `--list-rules` で、説明と置き換え方は HTML の「ルール別」タブで確認できます。

| カテゴリ | 例 |
|---|---|
| AndroidX・ライブラリ移行 | Support Library、Kotlin synthetics、ViewModelProviders、LocalBroadcastManager、Butter Knife、Apache HTTP、FirebaseInstanceId、GCM |
| Activity・Fragment | startActivityForResult、onBackPressed、setRetainInstance、onActivityCreated、setTargetFragment、setHasOptionsMenu、@OnLifecycleEvent、android.app.Fragment |
| 非同期・Coroutines | AsyncTask、Looper を指定しない Handler()、BroadcastChannel、GlobalScope、RxJava 1 / 2 |
| UI・View | ProgressDialog、systemUiVisibility、statusBarColor、Resources.getColor(id)、Html.fromHtml(String)、fill_parent、`<fragment>` タグ |
| システムAPI | NetworkInfo、IntentService、getParcelableExtra(key)、updateConfiguration、Camera1、端末識別子 |
| ストレージ・権限 | getExternalStorageDirectory、requestLegacyExternalStorage、MODE_WORLD_READABLE |
| ビルド設定 | jcenter()、compile / provided、Manifest の package 属性、lintOptions などの旧 DSL、kotlinOptions、enableJetifier、kapt |
| テスト | runBlockingTest、ActivityTestRule、旧 AndroidJUnit4 |
| プロジェクト内 | `@Suppress("DEPRECATION")` で警告を隠している箇所、プロジェクト内の `@Deprecated` |

ルールの「内容」と「置き換え方」は、作成時点の公式ドキュメントと知見に基づいています。移行するときは、各ライブラリの最新のリリースノートも確認してください。

## HTML レポートの操作

| タブ | 内容 |
|---|---|
| ルール別 | ルールごとの件数・ファイル数・置き換え方。行をクリックすると説明を開きます。`--compare` を使うと「前回比」の列が出ます |
| ファイル別 | 重要度ごとの件数の内訳。既定では、重要度の高い検出が多い順に並びます |
| モジュール別 | モジュールごとの件数。クリックすると、そのモジュールで絞り込みます |
| 検出箇所 | ファイルごとに、行番号・ルール・該当コード（検出部分を強調）を表示します。クリックすると右に詳細を表示します |

- 上部の重要度のカードをクリックすると、その重要度の表示を切り替えます
- 左側で、カテゴリ・モジュール・ソースセット・ファイルの種類による絞り込みと、検索（パス・コード・ルール名）ができます
- 「パスをコピー」で `path:line` をコピーします（エディタの「ファイルを開く」に貼り付けられます）
- 「CSV」ボタンで、現在の絞り込み結果を CSV に書き出します
- `/` で検索欄へ移動し、`Esc` で詳細を閉じます

## 検出を除外する

誤検出や、意図的に使っている箇所は、コメントで除外できます。除外した件数は HTML に表示します。

```kotlin
val executor = AsyncTask.THREAD_POOL_EXECUTOR // deprecation-scan:ignore[async-task]
val handler = Handler() // deprecation-scan:ignore          ← その行のすべてのルールを除外

// deprecation-scan:ignore-next-line[async-task,handler-no-looper]
val legacy = LegacyAsync(Handler())
```

```xml
<!-- deprecation-scan:ignore-next-line[xml-fragment-tag] -->
<fragment android:name="com.example.MapFragment" ... />
```

`gradle.properties` は行の途中にコメントを書けないため、前の行に `# deprecation-scan:ignore-next-line[...]` を書きます。

パス単位で除外する場合は `--exclude`、ルール単位で除外する場合は `--disable` を使います。

## ルールの書式

ルールは `rules.json` に書いています。プロジェクト固有のルール（社内の旧ユーティリティなど）は別の JSON に書き、`--rules` で読み込みます。

```json
{
  "rules": [
    {
      "id": "legacy-api-client",
      "severity": "medium",
      "category": "プロジェクト内",
      "title": "旧 ApiClient",
      "targets": ["kotlin", "java"],
      "pattern": "\\bLegacyApiClient\\b",
      "message": "2025 年に新しい ApiClient に置き換えました。",
      "replacement": "com.example.network.ApiClient を使います。"
    },
    { "id": "kapt", "disabled": true },
    { "id": "async-task", "severity": "high", "title": "AsyncTask", "targets": ["code"], "pattern": "\\bAsyncTask\\b" }
  ]
}
```

| 項目 | 必須 | 説明 |
|---|---|---|
| `id` | ○ | ルール ID。組み込みのルールと同じ id にすると上書きします |
| `severity` | ○ | `high` / `medium` / `low` / `info` |
| `title` | ○ | 表示名 |
| `targets` | ○ | `kotlin` / `java` / `gradle` / `toml` / `properties` / `manifest` / `xml`。`code` は kotlin + java、`all` はすべて |
| `pattern` | ○ | Python の正規表現。複数行モード（`^` `$` は行頭・行末）で、ファイル全体に対して検索します。同じ行で複数回一致しても 1 件と数えます |
| `require` | | この正規表現がファイル内にあるときだけ `pattern` を検索します（誤検出を減らすため） |
| `match_strings` | | `true` にすると、Kotlin / Java の文字列リテラルの中も検索します（`@Suppress("DEPRECATION")` の検出用） |
| `category` / `message` / `replacement` | | カテゴリ・内容・置き換え方 |
| `disabled` | | `true` にすると、その id のルールを無効にします |

## 制限事項（正規表現ベースの解析のため）

- 型推論はしません。たとえば `channel-offer` は、`java.util.Queue` の `offer` も検出します（誤検出の可能性がある旨をルールの説明に書いています）
- メソッドの引数の数で判定するルール（`Html.fromHtml`、`getParcelableExtra` など）は、引数の中の括弧が 1 段までのときだけ正しく判定します
- `minSdk` を見て判定することはしません（`overridePendingTransition` のように、バージョン分岐の中で使っている場合も検出します）
- Kotlin の文字列テンプレート `${...}` の中のコードは、文字列として扱います（検出しません）
- 1 つのパターンが複数行にまたがって一致した場合は、一致の開始行で数えます

## 開発

```sh
python3 -m unittest -v test_deprecation_scan.py
```

`testdata/legacy-sample/` はテスト用のダミーのプロジェクトです。検出されるべき行に `expect: <rule-id>` という印のコメントを付けていて、実際の検出結果と完全に一致することを確かめます。ルールを追加・変更したときは、サンプルにも検出例（と、誤検出しないことを確かめる例）を追加してください。すべてのルールにサンプルがあることもテストで確かめます。

## ファイル構成

- `deprecation_scan.py` — 走査・検出・出力
- `rules.json` — 組み込みのルール
- `template.html` — HTML レポート（`deprecation_scan.py` がデータを埋め込んで出力します）
- `test_deprecation_scan.py` / `testdata/` — テスト
