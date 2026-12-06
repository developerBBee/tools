import com.android.build.api.dsl.ApplicationExtension
import convention.ProjectConfig
import convention.addAndroidCommonDependencies
import convention.configureJava
import convention.configureUnitTests
import convention.libs
import convention.pluginId
import org.gradle.api.Plugin
import org.gradle.api.Project
import org.gradle.kotlin.dsl.configure

/** :app 用。Kotlin は AGP 9 の built-in Kotlin でコンパイルされる。 */
class AndroidApplicationConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(libs.pluginId("android.application"))
        pluginManager.apply(libs.pluginId("convention.detekt"))

        extensions.configure<ApplicationExtension> {
            compileSdk = ProjectConfig.COMPILE_SDK
            defaultConfig {
                minSdk = ProjectConfig.MIN_SDK
                targetSdk = ProjectConfig.TARGET_SDK
                testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
            }
            compileOptions.configureJava()
            testOptions.unitTests.configureUnitTests()
        }
        addAndroidCommonDependencies()
    }
}
