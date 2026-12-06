// ドメイン層: Repository のインターフェースと UseCase。Android・Hilt・データ層に依存しない。
plugins {
    alias(libs.plugins.convention.jvm.library)
}

dependencies {
    api(projects.core.model)
    implementation(projects.core.common)
    implementation(libs.javax.inject)

    testImplementation(projects.core.testing)
}
