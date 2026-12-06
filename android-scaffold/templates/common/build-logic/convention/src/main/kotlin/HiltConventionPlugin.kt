import convention.libs
import convention.library
import convention.pluginId
import org.gradle.api.Plugin
import org.gradle.api.Project
import org.gradle.kotlin.dsl.dependencies

/** Hilt（KSP）を有効にする。Android / JVM どちらのモジュールにも適用できる。 */
class HiltConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(libs.pluginId("ksp"))
        dependencies {
            add("ksp", libs.library("hilt.compiler"))
        }

        pluginManager.withPlugin(libs.pluginId("kotlin.jvm")) {
            dependencies {
                add("implementation", libs.library("hilt.core"))
            }
        }

        pluginManager.withPlugin("com.android.base") {
            pluginManager.apply(libs.pluginId("hilt"))
            dependencies {
                add("implementation", libs.library("hilt.android"))
            }
        }
    }
}
