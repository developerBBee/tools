package com.example.log

import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.runtime.Composable
import kotlin.contracts.contract
import timber.log.Timber

class MainActivity : AppCompatActivity() {

    private var count = 0

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val listener = object : Runnable {
            override fun run() {
                count++
            }
        }
        fun local() {
            count--
        }
        listOf(1).forEach { count += it }
        listener.run()
        local()
    }

    private fun reset() { count = 0 }

    fun empty() {}

    fun emptySpaced() { }

    fun withComment() { // コメント
        count = 2
    }

    fun typed(): Int = count + 1

    fun untyped() = count + 1

    fun chained(): List<Int> = listOf(1, 2, 3)
        .map { it * 2 }
        .filter { it > 2 }

    fun branch(flag: Boolean): String =
        if (flag)
            "yes"
        else
            "no"

    fun <T> List<T>.second(): T {
        return this[1]
    }

    fun `name with spaces`() {
        count = 3
    }

    fun price(): String = "\$1 { not a brace"

    @OptIn(kotlin.contracts.ExperimentalContracts::class)
    fun isReady(value: Any?): Boolean {
        contract {
            returns(true) implies (value != null)
        }
        return value != null
    }

    fun withDefault(
        a: Int = 1,
        b: String = "x",
    ): String
    {
        return b + a
    }

    fun already() {
        Timber.v("MainActivity.already") // android-add-log
        count = 4
    }

    @Composable
    fun Greeting(name: String) {
        println(name)
    }

    override fun toString(): String = "MainActivity($count)"

    override fun equals(other: Any?): Boolean {
        return other is MainActivity
    }

    override fun hashCode(): Int = count

    companion object {
        fun create(): MainActivity {
            return MainActivity()
        }

        const val TAG = "Main"
    }

    class Inner {
        fun work() {
            println("inner")
        }
    }

    inner class Holder {
        fun hold() = Unit
    }
}
