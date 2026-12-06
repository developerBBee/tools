# android-scaffold

Android のマルチモジュール・クリーンアーキテクチャ構成（Now in Android 型）の雛形を対話式で生成するツール。
Python 3.8 以上の標準ライブラリのみで動作する。

## 使い方

プロジェクトを作りたいディレクトリで実行する（その中に `<アプリ名>/` が作られる）。

```sh
python3 path/to/tools/android-scaffold/android_scaffold.py
```

対話で以下を入力する（`[ ]` 内は既定値。Enter でそのまま採用）。

| 項目 | 内容 |
|---|---|
| アプリ名 | 表示名・ルートプロジェクト名・Application クラス名の元になる（例: `My App` → `MyApp/`, `MyAppApplication`） |
| パッケージ名 | namespace と applicationId（既定: `com.example.<アプリ名>`） |
| minSdk | 26 以上（既定: 26）。compileSdk / targetSdk は 37 |
| UI | `view`（View + Fragment + Navigation Component）。現在はこれのみ |
| DI | `hilt`。現在はこれのみ |
| 通信ライブラリ | `retrofit`（Retrofit + OkHttp）/ `ktor`（Ktor Client） |

引数で指定すると対話を省略できる。`-y` を付けると未指定の項目は既定値になる。

```sh
python3 android_scaffold.py -y --name "My App" --package com.example.myapp --network ktor -o ~/projects
```

| オプション | 説明 |
|---|---|
| `--name` / `--package` / `--min-sdk` | 上の表の各項目 |
| `--ui` / `--di` / `--network` | 構成の選択 |
| `-o, --output-dir` | この中に `<アプリ名>/` を作る（既定: カレント）。空でない既存ディレクトリには出力しない |
| `-y, --yes` | 質問せず、未指定の項目は既定値を使う |
| `--no-wrapper` | gradlew を生成しない |

gradlew は、PATH 上の `gradle` か `~/.gradle/wrapper/dists` にある Gradle を使って生成する。
見つからない場合は `gradle-wrapper.properties` だけを出力する（Android Studio で開けば動く）。

## 生成される構成

```
app
feature/postlist, feature/postdetail     一覧→詳細のサンプル（API → Room → Repository → UseCase → ViewModel → Fragment）
core/model, domain, common, testing      純 Kotlin
core/data, network, database, datastore
core/designsystem, ui, navigation
build-logic                              convention plugin
```

- AGP 9（built-in Kotlin）/ Kotlin 2.4 / Gradle 9.9 / Version Catalog / typesafe project accessors
- Hilt（KSP）、Room、DataStore、kotlinx.serialization、Coroutines / Flow
- flavor: `dev` / `stg` / `prod`（`BASE_URL` を切り替え）
- テスト: domain は Kotest、それ以外は JUnit4 + MockK + Turbine
- detekt + ktlint（detekt-formatting）、GitHub Actions（detekt / test / lint / assemble）

依存の向きやモジュールの追加手順は、生成されたプロジェクトの `README.md` に書かれている。

## テンプレートの仕組み

`templates/` 以下を次の順に重ねて出力する（同じパスは後のものが優先）。

| ディレクトリ | 内容 |
|---|---|
| `templates/common/` | 常に使う（ビルド設定・core の UI 非依存部分） |
| `templates/ui/<ui>/` | UI 方式ごと（app・feature・designsystem・ui・navigation・feature 用 convention plugin） |
| `templates/network/<network>/` | 通信ライブラリごと（core:network の実装と DI） |

- ファイル内の `{{package}}` などを置換する（使えるキーは `build_context()` を参照）
- パス中の `__package__` はパッケージのディレクトリ（`com/example/app`）、`__app_class__` はクラス名の接頭辞に置換する
- `%%if key == value` / `%%if key != value` / `%%else` / `%%endif` の行で条件分岐できる（`key` は `ui` / `di` / `network`）
- `gitignore.txt` は `.gitignore` として出力する（このリポジトリ自体の git に影響させないため）
- `.kt` の import はパッケージ名の置換後に ktlint の順序で並べ直す

新しいパターン（例: Compose）を追加するときは、`android_scaffold.py` の `UI_CHOICES` などに選択肢を足し、
`templates/ui/compose/` を用意する。
