import com.android.build.api.dsl.LibraryExtension
import convention.ProjectConfig
import convention.addAndroidCommonDependencies
import convention.configureJava
import convention.configureUnitTests
import convention.libs
import convention.pluginId
import org.gradle.api.Plugin
import org.gradle.api.Project
import org.gradle.kotlin.dsl.configure

/** Android ライブラリモジュール共通。 */
class AndroidLibraryConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(libs.pluginId("android.library"))
        pluginManager.apply(libs.pluginId("convention.detekt"))

        extensions.configure<LibraryExtension> {
            compileSdk = ProjectConfig.COMPILE_SDK
            defaultConfig {
                minSdk = ProjectConfig.MIN_SDK
                testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
            }
            compileOptions.configureJava()
            testOptions.unitTests.configureUnitTests()
        }
        addAndroidCommonDependencies()
    }
}
