package com.example.nn

class User(val name: String?, age: Int?, val nick: String? = "n", val note: String? = null) { // expect: nonnull nonnull nonnull
    private val ageText: String? = age.toString() // expect: nonnull
}
data class Copied(val a: String?, val b: String?) // expect: nonnull
class NoCall(val a: String?)
class OnlyTest(val a: String?)
class FromJava(val a: String?, val b: String?) // expect: nonnull
open class Parent(val a: String?, val b: String?) // expect: nonnull
class Child : Parent("a", null)
class Child2 : Parent {
    constructor() : super("c", "d")
}
enum class Level(val label: String?, val hint: String?) { // expect: nonnull
    LOW("low", null),
    HIGH("high", "h");
    val x: String? = "x" // expect: nonnull
}
class Mutable(var a: String?, var b: String?) // expect: nonnull
class WithRef(val a: String?) // expect: review
class Secondary(val a: String?) { // expect: nonnull
    constructor(n: Int) : this("n$n")
    constructor(n: Int, s: String?) : this(s ?: "")
}
class Secondary2(val a: String?) {
    constructor(n: Int) : this(null)
}
class Outer {
    class User(val name: String?)
    fun f() = User(null)
}

fun build(m: Mutable) {
    User("a", 1)
    User("b", 2, "x", "y")
    Copied("a", "b").copy(b = null)
    Copied("a", "b").copy("c")
    m.a = "x"
    m.b = null
    Mutable("a", "b")
    listOf("a").map(::WithRef)
    WithRef("x")
    Secondary("s")
    Secondary2("s")
}
