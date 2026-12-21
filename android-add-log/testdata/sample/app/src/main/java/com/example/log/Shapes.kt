package com.example.log

interface Shape {
    fun area(): Double

    fun describe(): String {
        return "shape"
    }
}

abstract class Base {
    abstract fun run()

    open fun stop() {
    }
}

enum class Color(val rgb: Int) {
    RED(0xff0000) {
        override fun label() = "red"
    },
    GREEN(0x00ff00) {
        override fun label(): String {
            return "green"
        }
    };

    abstract fun label(): String

    fun hex(): String {
        return Integer.toHexString(rgb)
    }
}

data class Point(val x: Int, val y: Int) {
    fun plus(other: Point): Point =
        Point(x + other.x, y + other.y)
}

open class Parent

class Session : Parent {
    private var seed = 0

    init {
        seed = 1
    }

    constructor(seed: Int) : super() {
        this.seed = seed
    }

    constructor() : this(0)
}

object Registry {
    private val map = mutableMapOf<String, Int>()

    fun register(name: String) {
        map[name] = map.size
    }
}

fun interface Callback {
    fun call()
}

typealias Handler = (String) -> Unit

val handler: Handler = fun(s: String) {
    println(s)
}
