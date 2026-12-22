package com.example.log

import timber.log.Timber

/** 文字列テンプレートの中の文字列に { があっても、関数を見つけられること。 */
class Templates(private val map: Map<String, String>) {
    val label = "${map["{"] ?: "none"} items"

    fun first(): String {
        return label
    }

    fun second(x: Boolean) {
        println("${if (x) "}" else "{"}")
    }
}
