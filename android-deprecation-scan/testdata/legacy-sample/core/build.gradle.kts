plugins {
    id("com.android.library")
    kotlin("android")
    kotlin("android.extensions") // expect: kotlin-android-extensions-plugin
}

android {
    namespace = "com.example.core"
    compileSdk = 34
    packagingOptions { // expect: gradle-dsl-renamed
        resources.excludes += "META-INF/*"
    }
}

repositories {
    jcenter() // expect: jcenter
}

dependencies {
    implementation(libs.androidx.core)
    compile("com.squareup.okhttp3:okhttp:3.12.0") // expect: gradle-old-configuration
}
