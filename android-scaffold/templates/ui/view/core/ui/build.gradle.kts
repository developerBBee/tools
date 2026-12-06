// 画面をまたいで使う UI 部品・拡張関数（View 版）。
plugins {
    alias(libs.plugins.convention.android.library)
}

android {
    namespace = "{{package}}.core.ui"
    buildFeatures {
        viewBinding = true
    }
}

dependencies {
    api(libs.androidx.fragment.ktx)
    api(libs.androidx.lifecycle.runtime.ktx)
}
