package com.example.nn

class JavaTarget {
    var prop: String? = "a" // expect: nonnull
    var nulled: String? = "a"
    var twoWay: String? = "a"
    var boxed: Int? = 1 // expect: review
    fun plain(a: String?) = println(a) // expect: nonnull
    fun fromVariable(a: String?) = println(a)
    fun onLayout(a: String?) = println(a)
    fun self() {
        plain("k")
        fromVariable("k")
        onLayout("k")
    }
}
