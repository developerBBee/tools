// feature 間の画面遷移の取り決め（ディープリンク URI）。feature 同士を直接依存させないために使う。
plugins {
    alias(libs.plugins.convention.android.library)
}

android {
    namespace = "{{package}}.core.navigation"
}

dependencies {
    api(libs.androidx.navigation.fragment.ktx)
}
