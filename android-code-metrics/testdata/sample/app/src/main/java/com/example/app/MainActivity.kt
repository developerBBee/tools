package com.example.app

import android.os.Bundle
import android.view.View

class MainActivity() : AppCompatActivity(), // expect-class: MainActivity functions=7
    View.OnClickListener {

    private val handler = object : Runnable {
        override fun run() { // expect: run class=MainActivity cc=1 nest=0 params=0 lines=2
        }
    }

    var count: Int = 0
        get() = field + 1 // expect: count.get class=MainActivity cc=1 lines=1
        set(value) { // expect: count.set class=MainActivity cc=2 nest=1 params=1 lines=3
            if (value >= 0) { field = value }
        }

    init { // expect: init class=MainActivity cc=2 params=0
        if (count == 0) count = 1
    }

    constructor(name: String) : this() { // expect: constructor class=MainActivity cc=1 params=1
        println(name)
    }

    override fun onCreate(savedInstanceState: Bundle?) { // expect: onCreate class=MainActivity cc=3 params=1 lines=5
        super.onCreate(savedInstanceState)
        val x = savedInstanceState?.getInt("a") ?: 0
        if (x > 0) println(x)
    }

    override fun onClick(v: View?) = Unit // expect: onClick class=MainActivity cc=1 params=1

    companion object { // expect-class: MainActivity.Companion functions=1
        const val KEY = "key"
        @JvmStatic fun newInstance(): MainActivity = MainActivity("x") // expect: newInstance class=MainActivity.Companion
    }

    inner class Inner { // expect-class: MainActivity.Inner functions=1
        fun `does something`(a: Int, b: Int,) {} // expect: does something class=MainActivity.Inner params=2
    }
}

enum class Mode(val id: Int) { // expect-class: Mode functions=2
    ON(1) {
        override fun label() = "on" // expect: label class=Mode
    },
    OFF(0) {
        override fun label(): String { // expect: label class=Mode lines=3
            return "off"
        }
    };

    abstract fun label(): String
}

interface Repo { // expect-class: Repo functions=1
    fun load(id: String): String
    fun save(id: String,
             value: String): Boolean
    fun describe(): String { // expect: describe class=Repo
        return "repo"
    }
}

fun interface Callback { // expect-class: Callback functions=0
    fun call(x: Int)
}

data class Point(val x: Int, val y: Int) // expect-class: Point functions=0 lines=1

object Singleton { // expect-class: Singleton functions=1 lines=3
    fun value() = Point::class.java.name // expect: value class=Singleton
}

sealed class Result { // expect-class: Result functions=0
    class Success(val value: Int) : Result() // expect-class: Result.Success functions=0
    object Failure : Result() // expect-class: Result.Failure functions=0
}
