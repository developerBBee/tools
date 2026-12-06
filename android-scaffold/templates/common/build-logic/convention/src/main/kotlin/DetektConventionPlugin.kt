import convention.libs
import convention.library
import convention.pluginId
import io.gitlab.arturbosch.detekt.extensions.DetektExtension
import org.gradle.api.Plugin
import org.gradle.api.Project
import org.gradle.kotlin.dsl.configure
import org.gradle.kotlin.dsl.dependencies

/** detekt + ktlint（detekt-formatting）。設定は config/detekt/detekt.yml。 */
class DetektConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(libs.pluginId("detekt"))

        extensions.configure<DetektExtension> {
            buildUponDefaultConfig = true
            parallel = true
            config.setFrom(rootProject.file("config/detekt/detekt.yml"))
            source.setFrom("src/main/kotlin", "src/test/kotlin")
        }
        dependencies {
            add("detektPlugins", libs.library("detekt.formatting"))
        }
    }
}
