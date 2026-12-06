plugins {
    alias(libs.plugins.convention.android.feature)
}

android {
    namespace = "{{package}}.feature.postlist"
}

dependencies {
    implementation(libs.androidx.swiperefreshlayout)
}
