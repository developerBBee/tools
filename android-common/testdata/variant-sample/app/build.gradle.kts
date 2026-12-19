plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.example.v"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.example.v"
        minSdk = 21
        // lib にだけある store 次元は google を使う
        missingDimensionStrategy("store", "google")
    }

    flavorDimensions += listOf("tier", "env")
    productFlavors {
        create("free") { dimension = "tier" }
        create("paid") { dimension = "tier" }
        create("dev") { dimension = "env" }
        create("prod") { dimension = "env" }
        // 名前に "test" を含むが、テスト用ではないフレーバー
        create("latest") { dimension = "env" }
    }

    buildTypes {
        getByName("release") { isMinifyEnabled = true }
        create("staging") {
            initWith(getByName("debug"))
            matchingFallbacks += listOf("debug")
        }
    }

    sourceSets {
        // src/ の外にある独自のディレクトリ
        getByName("paid") {
            java.srcDir("flavors/paid/java")
            res.srcDir("flavors/paid/res")
        }
    }
}

dependencies {
    implementation(project(":lib"))
    "freeImplementation"("com.example:ads:1.0.0")
    debugImplementation("com.example:debugtools:1.0.0")
    testImplementation("junit:junit:4.13.2")
    "testFreeImplementation"("org.mockito:mockito-core:5.0.0")
}
