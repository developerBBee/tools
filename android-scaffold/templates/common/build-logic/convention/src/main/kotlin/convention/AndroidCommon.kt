package convention

import com.android.build.api.dsl.CompileOptions
import com.android.build.api.dsl.UnitTestOptions
import org.gradle.api.Project
import org.gradle.kotlin.dsl.dependencies

internal fun CompileOptions.configureJava() {
    sourceCompatibility = ProjectConfig.JAVA_VERSION
    targetCompatibility = ProjectConfig.JAVA_VERSION
}

internal fun UnitTestOptions.configureUnitTests() {
    // android.jar のスタブ（Log など）を呼んでも例外にしない
    isReturnDefaultValues = true
}

/** Android モジュール共通の依存。テスト用の共通部品は :core:testing にまとめている。 */
internal fun Project.addAndroidCommonDependencies() {
    dependencies {
        add("implementation", libs.library("kotlinx.coroutines.android"))
        if (path != ":core:testing") {
            add("testImplementation", project(":core:testing"))
        }
    }
}
