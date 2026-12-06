package convention

import org.gradle.api.JavaVersion

/** 全モジュール共通のビルド設定値。 */
internal object ProjectConfig {
    const val COMPILE_SDK = {{compile_sdk}}
    const val TARGET_SDK = {{target_sdk}}
    const val MIN_SDK = {{min_sdk}}
    val JAVA_VERSION = JavaVersion.VERSION_17
}
