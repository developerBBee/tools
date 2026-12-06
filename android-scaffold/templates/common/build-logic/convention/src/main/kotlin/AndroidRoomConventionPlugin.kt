import androidx.room.gradle.RoomExtension
import convention.libs
import convention.library
import convention.pluginId
import org.gradle.api.Plugin
import org.gradle.api.Project
import org.gradle.kotlin.dsl.configure
import org.gradle.kotlin.dsl.dependencies

/** Room（KSP）を有効にする。スキーマは <module>/schemas に出力し、Git 管理する。 */
class AndroidRoomConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(libs.pluginId("room"))
        pluginManager.apply(libs.pluginId("ksp"))

        extensions.configure<RoomExtension> {
            schemaDirectory("$projectDir/schemas")
        }
        dependencies {
            add("implementation", libs.library("room.runtime"))
            add("implementation", libs.library("room.ktx"))
            add("ksp", libs.library("room.compiler"))
        }
    }
}
