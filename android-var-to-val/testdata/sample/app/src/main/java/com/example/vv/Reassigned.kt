package com.example.vv.reassigned

import com.example.vv.reassigned.aliased as renamed

// 見落としやすい再代入のケース。行末の expect: が期待する判定（印のない var は再代入があるので、検出してはいけない）
class CompanionAccess {
    fun f() { instance = this; count++; this@CompanionAccess.hashCode() }
    fun g() { Companion.viaName = 1 }
    companion object {
        private var instance: CompanionAccess? = null
        private var count = 0
        private var viaName = 0
        var withPrivateSet = 0
            private set
    }
    fun h() { withPrivateSet += 1 }
}

class NamedCompanion {
    fun f() { named = 1 }
    companion object Factory { private var named = 0 }
}

class Operators {
    private var a1 = 0
    private var a2 = 0
    private var a3 = 0
    private var a4: Int? = 0
    private var a5 = 0
    private var a6 = 0
    private var a7 = 0
    private var a8 = 0
    private var a9 = 0
    var p1 = 0
        private set
    var p2 = 0
        private set
    var p3 = 0; private set
    fun f(c: Boolean, l: List<Operators>) {
        if (c) ++a1
        while (c) --a2
        ++this@Operators.a3
        a4!!++
        ++l[0].a5
        ++l.first().a6
        val z = 1 and ++a7
        (a8)++
        ++(a9)
        if (c) ++p1 else --this.p2
        this.p3 -= 1
    }
    fun local(c: Boolean) {
        var n = 0
        if (c) ++n
        var m = 0
        for (i in 0..3) --m
        println(n + m)
    }
}

class DefaultLambda(private val cb: () -> Unit = {}, var afterLambda: Int = 0) {
    private var viaThis = 0
    var outside = 0
    var setInside = 0
        private set
    fun f() { this.viaThis = 1; this.setInside++; afterLambda = 2 }
}
class SuperLambda : Base2({ println() }) {
    private var viaThis2 = 0
    fun f() { this.viaThis2 = 1 }
}
class Outsider { fun f(d: DefaultLambda) { d.outside = 1 } }

class Target {
    var heading = ""
    var body = ""
    var sub = 0
    var ext = 0
    var exprExt = 0
    var neverSet = 0 // expect: public
}
open class Parent {
    var viaObject = 0
}
class Screen(private val t: Target) {
    var heading = ""
    var body = ""
    var sub = 0
    var ext = 0
    var viaObject = 0
    var exprExt = 0
    fun f() {
        t.apply { heading = "a" }
        with(t) { this.body = "b" }
        t.run { sub++ }
        heading = "x"; body = "x"; sub = 1; ext = 1; viaObject = 1; exprExt = 1
    }
    fun Target.setExt() { ext = 1 }
    fun Target.inc() = exprExt++
    fun o() = object : Parent() { fun q() { viaObject = 2 } }
}

class Outer {
    private var shared = 0
    inner class In {
        var shared = 0
        fun f() { this@Outer.shared = 1; shared = 2 }
    }
}

class LocalVsMember {
    fun f() {
        var state = 0
        state = 1
        val o = object : Runnable {
            var state = 0
            override fun run() { state = 1 }
        }
        println(state)
    }
}

class 日本語 {
    private var 件数 = 0
    fun f() { 件数 = 1; 件数++ }
}

var aliased = 0
fun useAlias() { renamed = 1 }

fun deferredLoops(l: List<Int>, c: Boolean) {
    var d1: Int
    for (i in l)
        d1 = i
    var d2: Int
    for (i in l) if (c) { d2 = i }
    var d3: Int
    for (i in l) when (i) { 1 -> d3 = i }
    var d4: Int
    try { d4 = 1 } catch (e: Exception) { d4 = 2 }
    var d5: Int
        = 3
    d5 = 4
    label@ d5 = 4
}

class CustomView { var bound = 0 }
class JavaRef { var byRef = 0 }
class JavaSpace { var spaced = 0 }

enum class Entry {
    A {
        private var inEntry = 0
        private var inEntryNever = 0 // expect: val
        override fun f() { this.inEntry = 1 }
    },
    B(1) { override fun f() {} };
    constructor(x: Int = 0)
    abstract fun f()
}

// 再代入がないもの。上のケースへの対応で、検出しなくなっていないこと
class StillDetected(private val cb: () -> Unit = {}, var ctorAfterLambda: Int = 0) { // expect: public
    private var never = 0 // expect: val
    private var compared = 0 // expect: val
    fun f(list: List<Int>) {
        var local = 0 // expect: val
        if (local == 1) println(never)
        println(compared == 2)
    }
    companion object {
        private var companionNever = 0 // expect: val
    }
}
class SameNameA { var plainLambda = 0 } // expect: public
class SameNameB {
    private var plainLambda = 0
    fun f(list: List<Int>) = list.forEach { plainLambda = it }
}
fun deferredOk(c: Boolean) {
    var ok1: Int // expect: val
    if (c) { ok1 = 1 }
    var ok2: Int // expect: review
    if (c) ok2 = 1
    else ok2 = 2
    var ok3: Int // expect: val
    try { ok3 = 1 } catch (e: Exception) { return }
}
