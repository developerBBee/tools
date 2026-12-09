plugins {
    id("com.android.library")
    kotlin("android")
}

android {
    namespace = "com.example.core"
    sourceSets {
        getByName("main") {
            java.srcDir("src/shared/java")
        }
    }
}
