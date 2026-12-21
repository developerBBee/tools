plugins {
    id("com.android.library")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.example.core"
    compileSdk = 34
}

dependencies {
    // バージョンカタログの別名（jakewharton-timber → libs.jakewharton.timber）を、複数行の括弧で api に書く
    api(
        libs.jakewharton.timber
    )
    testImplementation(libs.junit)
}
