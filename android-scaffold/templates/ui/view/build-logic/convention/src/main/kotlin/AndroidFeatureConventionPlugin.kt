import com.android.build.api.dsl.LibraryExtension
import convention.libs
import convention.library
import convention.pluginId
import org.gradle.api.Plugin
import org.gradle.api.Project
import org.gradle.kotlin.dsl.configure
import org.gradle.kotlin.dsl.dependencies

/**
 * feature モジュール用（View + ViewBinding + Hilt）。
 * feature は domain（UseCase）にだけ依存し、data 層や他の feature には依存しない。
 */
class AndroidFeatureConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(libs.pluginId("convention.android.library"))
        pluginManager.apply(libs.pluginId("convention.hilt"))

        extensions.configure<LibraryExtension> {
            buildFeatures {
                viewBinding = true
            }
        }

        dependencies {
            add("implementation", project(":core:domain"))
            add("implementation", project(":core:model"))
            add("implementation", project(":core:common"))
            add("implementation", project(":core:ui"))
            add("implementation", project(":core:designsystem"))
            add("implementation", project(":core:navigation"))

            add("implementation", libs.library("androidx.fragment.ktx"))
            add("implementation", libs.library("androidx.lifecycle.viewmodel.ktx"))
            add("implementation", libs.library("androidx.lifecycle.runtime.ktx"))
            add("implementation", libs.library("androidx.navigation.fragment.ktx"))
            add("implementation", libs.library("androidx.recyclerview"))
            add("implementation", libs.library("material"))
        }
    }
}
