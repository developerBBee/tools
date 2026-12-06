# {{app_name}}

マルチモジュール・クリーンアーキテクチャ構成の Android アプリ。

| 項目 | 内容 |
|---|---|
%%if ui == view
| UI | View (XML) + ViewBinding、単一 Activity + Fragment、Navigation Component |
%%endif
%%if di == hilt
| DI | Hilt（KSP） |
%%endif
%%if network == retrofit
| 通信 | Retrofit + OkHttp + kotlinx.serialization |
%%endif
%%if network == ktor
| 通信 | Ktor Client（OkHttp エンジン）+ kotlinx.serialization |
%%endif
| ローカル保存 | Room（DB）、DataStore Preferences（設定値） |
| 非同期 | Kotlin Coroutines / Flow |
| テスト | domain: Kotest / その他: JUnit4 + MockK + Turbine + kotlinx-coroutines-test |
| 静的解析 | detekt + ktlint（detekt-formatting）、Android Lint |
| ビルド | AGP 9（built-in Kotlin）、Version Catalog、build-logic（convention plugin） |

## ビルド

```sh
./gradlew assembleDevDebug   # dev 環境の debug ビルド
./gradlew test               # 単体テスト
./gradlew detekt             # 静的解析（ktlint 含む）
./gradlew lintDevDebug       # Android Lint
```

環境（flavor）は `dev` / `stg` / `prod`。接続先は `app/build.gradle.kts` の `BASE_URL` で切り替える。

## モジュール構成

```
app                  Application / MainActivity / DI の組み立て / flavor
feature/
  postlist           投稿一覧画面（サンプル）
  postdetail         投稿詳細画面（サンプル）
core/
  model              ドメインモデル（純 Kotlin）
  domain             Repository interface と UseCase（純 Kotlin）
  data               Repository 実装（network / database / datastore を束ねる）
  network            API 通信
  database           Room
  datastore          DataStore
  common             Dispatcher、Result、時刻などの共通部品（純 Kotlin）
  designsystem       テーマ・色・寸法
  ui                 画面共通の UI 部品
  navigation         feature 間遷移の取り決め（ディープリンク）
  testing            テスト用の Fake / Rule
build-logic          convention plugin（モジュール共通のビルド設定）
```

### 依存の向き

```
app ──▶ feature:* ──▶ core:domain ──▶ core:model
 │         │                ▲
 │         └─▶ core:ui / designsystem / navigation
 │                          │
 └──────▶ core:data ────────┘
             ├─▶ core:network
             ├─▶ core:database
             └─▶ core:datastore
```

- **domain は何にも依存しない**（Android・DI フレームワーク・データ層を知らない）。Repository の interface を domain が持ち、data が実装する（依存性逆転）。
- **feature は domain にだけ依存する**。data 層の実装や他の feature には依存しない。
- **feature 間の遷移**は `core:navigation` のディープリンク URI 経由で行う（遷移先の Fragment クラスを参照しない）。
- **app だけが全モジュールを知っている**。DI のグラフ組み立てと flavor ごとの設定（`NetworkConfig` など）を担当する。

### データの流れ（オフラインファースト）

```
Fragment ─ observe ─▶ ViewModel(StateFlow<UiState>) ─▶ UseCase ─▶ Repository ─▶ Room (Flow)
                                    │                                │
                                    └─ refresh() ─▶ UseCase ─▶ Repository.refresh ─▶ API ─▶ Room に保存
```

画面は常に DB を監視し、API の結果は DB に書き込むことで画面に反映する（DB が唯一の情報源）。

## feature の追加手順

1. `feature/<name>/build.gradle.kts` を作る

   ```kotlin
   plugins {
       alias(libs.plugins.convention.android.feature)
   }

   android {
       namespace = "{{package}}.feature.<name>"
   }
   ```

2. `settings.gradle.kts` に `include(":feature:<name>")` を追加
3. `feature/<name>/src/main/res/navigation/<name>_graph.xml` を作り、`app/src/main/res/navigation/main_graph.xml` に `<include>` を追加
4. `app/build.gradle.kts` に `implementation(projects.feature.<name>)` を追加
5. 他の feature から遷移させる場合は、`core:navigation` の `AppDeepLinks` に URI を追加し、nav graph に同じ `<deepLink>` を書く

## convention plugin

| ID | 用途 |
|---|---|
| `{{plugin_prefix}}.android.application` | `:app` |
| `{{plugin_prefix}}.android.library` | Android ライブラリモジュール |
| `{{plugin_prefix}}.android.feature` | feature モジュール（library + Hilt + ViewBinding + 共通依存） |
| `{{plugin_prefix}}.android.room` | Room（KSP、スキーマ出力） |
| `{{plugin_prefix}}.hilt` | Hilt（KSP） |
| `{{plugin_prefix}}.jvm.library` | 純 Kotlin モジュール（テストは Kotest） |
| `{{plugin_prefix}}.detekt` | detekt + ktlint（上記すべてに自動適用） |

SDK バージョンなどの共通値は `build-logic/convention/src/main/kotlin/convention/ProjectConfig.kt`、ライブラリのバージョンは `gradle/libs.versions.toml` で管理する。
