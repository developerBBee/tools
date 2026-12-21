plugins {
    id("com.android.library")
}

android {
    namespace = "com.example.ui"
    compileSdk = 34
}

dependencies {
    implementation(libs.bundles.logging)
}
