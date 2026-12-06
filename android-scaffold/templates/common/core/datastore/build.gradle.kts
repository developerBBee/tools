plugins {
    alias(libs.plugins.convention.android.library)
    alias(libs.plugins.convention.hilt)
}

android {
    namespace = "{{package}}.core.datastore"
}

dependencies {
    api(libs.androidx.datastore.preferences)
}
