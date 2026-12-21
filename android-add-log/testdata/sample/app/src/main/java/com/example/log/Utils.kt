@file:JvmName("Utils")

package com.example.log

fun topLevel(a: Int): Int {
    return a * 2
}

suspend fun loadAsync() {
    println("load")
}

inline fun <reified T> typeName(): String = T::class.java.simpleName
