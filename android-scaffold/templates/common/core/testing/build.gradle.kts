// テスト用の共通部品（Fake、Rule）とテストライブラリをまとめる。各モジュールは testImplementation で参照する。
plugins {
    alias(libs.plugins.convention.jvm.library)
}

dependencies {
    api(projects.core.domain)
    api(projects.core.model)
    api(libs.junit4)
    api(libs.kotlinx.coroutines.test)
    api(libs.turbine)
    api(libs.mockk)
}
