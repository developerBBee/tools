package com.example.legacy

/** Timber 4 のモジュールの Kotlin（呼び出し元の判定は Timber.treeCount() と書く）。 */
class LegacyKotlin {
    fun greet(name: String): String {
        return "hello, " + name
    }
}
