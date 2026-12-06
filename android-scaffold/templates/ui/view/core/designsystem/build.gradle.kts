// 色・テーマ・寸法などの見た目の共通定義（View 版）。
plugins {
    alias(libs.plugins.convention.android.library)
}

android {
    namespace = "{{package}}.core.designsystem"
}

dependencies {
    api(libs.material)
}
