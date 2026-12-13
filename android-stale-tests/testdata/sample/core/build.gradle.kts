plugins {
    id("com.android.library")
}

android {
    namespace = "com.example.core"
}

dependencies {
    testImplementation(libs.junit)
    testImplementation("org.mockito:mockito-core:4.0.0")
}
