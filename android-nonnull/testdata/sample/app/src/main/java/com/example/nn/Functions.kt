package com.example.nn

// 関数の引数と戻り値
private fun greet(name: String?, times: Int? = 1) = println("$name $times") // expect: nonnull nonnull
private fun nullable(name: String?) = println(name)
private fun unknown(name: String?) = println(name)
private fun notCalled(name: String?) = println(name)
private fun named(a: String?, b: String?) = println("$a$b") // expect: nonnull nonnull
private fun defaulted(a: String? = null) = println(a)
private fun callback(tag: String?, block: (() -> Unit)?) = block?.invoke() // expect: nonnull
fun String.ext(suffix: String?) = this + suffix // expect: nonnull
fun referenced(a: String?): Unit = println(a) // expect: review
infix fun String.join(other: String?) = this + other

fun ret1(): String? = "a" // expect: nonnull
fun ret2(c: Boolean): String? { // expect: nonnull
    if (c) return "x"
    listOf(1).forEach { if (it > 1) return "y" }
    listOf(1).map { return@map null }
    return "z"
}
fun ret3(c: Boolean): String? {
    if (c) return null
    return "z"
}
fun ret4(m: Map<String, String>): String? = m["a"]
fun ret5(m: Map<String, String>): String? {
    val v = m["a"] ?: return null
    return v
}
fun ret6(): String? = throw IllegalStateException()
fun ret7(): String? { // expect: nonnull
    fun inner(): String? { return null }
    val o = object { fun x(): String? { return null } }
    println("${inner()}$o")
    return "x"
}
fun ret8(s: String?): String? { // expect: nonnull
    s ?: return "none"
    return s.trim()
}

interface Repo {
    fun find(id: String?): String?
    fun def(id: String?): String? = "d"
}
class RepoImpl : Repo {
    override fun find(id: String?): String? = "x"
    fun save(id: String?, value: Int?): String? { // expect: nonnull nonnull nonnull
        return "$id$value"
    }
    fun overload(a: String?) = println(a) // expect: nonnull
    fun overload(a: String?, b: Int) = println(a)
}
class Other { fun save(id: String?, value: Int?) = println(id) }
open class Base {
    open fun hook(a: String?): String? = "base" // expect: review review
    protected fun prot(a: String?) = println(a) // expect: nonnull
}
class Derived : Base() {
    override fun hook(a: String?): String? = null
    fun go() = prot("p")
}
@Marker fun marked(a: String?) = println(a) // expect: review
annotation class Marker

fun calls(repo: RepoImpl, other: Other, base: Base, loose: Any) {
    greet("a")
    greet("b", 2)
    nullable("a")
    nullable(null)
    unknown(System.getProperty("x"))
    named(b = "b", a = "a")
    defaulted("x")
    callback("t") { println() }
    callback("t", null)
    "a".ext("b")
    referenced("a")
    val f = ::referenced
    f("x")
    "a" join "b"
    repo.save("1", 2)
    other.save(null, null)
    repo.overload("a")
    repo.overload(null, 1)
    base.hook("h")
    marked("m")
}
