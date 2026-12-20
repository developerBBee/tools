package com.example.vv

import javax.inject.Inject

// プロパティのケース。行末の expect: が期待する判定（印のない var は検出しない）
class Properties(
    var ctorPublic: Int, // expect: public
    private var ctorPrivate: String, // expect: val
    var ctorAssigned: Int = 0,
    val notVar: Int = 1,
) {
    private var neverAssigned = 0 // expect: val
    private var assignedInMethod = 0
    private var assignedViaThis = 0
    private var incremented = 0
    var publicNever = "" // expect: public
    var publicAssignedElsewhere = 0
    internal var internalNever = 1L // expect: public
    protected var protectedNever = 1.0 // expect: public
    var withPrivateSet = 0 // expect: val
        private set
    var withPrivateSetAssigned = 0
        private set
    var customSetter = 0
        set(value) {
            field = value.coerceAtLeast(0)
        }
    var customGetter = 0
        get() = field + 1
    lateinit var late: String
    var lazyLike by lazy { 3 }
    @Inject
    var injected: Helper? = null // expect: review
    @JvmField var jvmField = 0 // expect: review
    @Suppress("unused") private var suppressed = 0 // expect: val
    @field:Volatile var volatileField = 0 // expect: review
    open var openProp = 0 // expect: review
    var referenced = 0 // expect: review
    var javaSet = 0
    var isEnabled = false
    var twoWay = ""
    var initOnly: Int // expect: review
    var initTwice: Int

    init {
        initOnly = 3
        initTwice = 1
        initTwice = 2
    }

    fun update() {
        assignedInMethod = 1
        this.assignedViaThis = 2
        incremented++
        withPrivateSetAssigned = 3
        ctorAssigned = 4
        println(::referenced)
    }

    companion object {
        var companionNever = 0 // expect: public
        private var companionPrivate = 0 // expect: val
        var companionAssigned = 0
    }

    inner class Inner {
        fun f() {
            assignedFromInner = 5
        }
    }

    private var assignedFromInner = 0
}

class Other {
    fun touch(p: Properties) {
        p.publicAssignedElsewhere = 5
        Properties.companionAssigned = 1
        p.apply {
            println(publicNever)
        }
    }
}

interface Store {
    var token: String
}

abstract class Base {
    abstract var name: String
    open var opened = 0 // expect: review
}

class Child : Base() {
    override var name: String = ""
    var childOnly = 0 // expect: public
}

var String.extLength: Int
    get() = length
    set(value) {}

private var topPrivate = 0 // expect: val
private var topPrivateAssigned = 0
var topPublic = "x" // expect: public
const val CONST = 1

fun touchTop() {
    topPrivateAssigned = 1
}

class SameNames {
    private var value = 0
    fun f() {
        value = 1
    }
}

class SameNames2 {
    private var value = 0 // expect: val
}

class ShadowByLocal {
    private var count = 0 // expect: val
    fun f() {
        var count = 1
        count = 2
        println(count)
    }
}

class Helper
