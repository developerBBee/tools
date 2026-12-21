package com.example.dc

import android.os.Parcelable
import kotlinx.parcelize.Parcelize

// 値だけを持つクラス
class Point(val x: Int, val y: Int) // expect: ready

class User( // expect: ready
    val id: Long,
    val name: String,
    val tags: List<String> = emptyList(),
    val scores: Map<String, Int> = mapOf("a" to 1, "b" to 2),
)

internal class Pair2<A, B>(val first: A, val second: B) // expect: ready

class WithDerived(val first: String, val last: String) { // expect: ready
    val full: String
        get() = "$first $last"
    val initials get() = first.take(1) + last.take(1)
    val lazyValue by lazy { first.length }
}

class Money(val amount: Long, val currency: String) { // expect: ready
    override fun equals(other: Any?): Boolean {
        if (other !is Money) return false
        return amount == other.amount && currency == other.currency
    }

    override fun hashCode(): Int = amount.hashCode() * 31 + currency.hashCode()

    override fun toString() = "Money($amount $currency)"
}

class Validated(val value: Int) { // expect: ready
    init {
        require(value >= 0) { "negative: ${value}" }
    }

    constructor(text: String) : this(text.toInt())

    companion object {
        fun zero() = Validated(0)
        val EMPTY = Validated(0)
    }
}

@Parcelize
class Place(val name: String, val lat: Double) : Parcelable // expect: ready

class Outer { // skip: noprops
    class Nested(val code: String) // expect: ready

    fun make(): Any {
        class Local(val n: Int) // expect: ready
        return Local(1)
    }
}

/* class Commented(val a: Int) */
val text = "class InString(val a: Int)"
val kclass = Point::class

class Ignored(val a: Int) // data-class:ignore
// data-class:ignore-next-line
class IgnoredNext(val a: Int)
