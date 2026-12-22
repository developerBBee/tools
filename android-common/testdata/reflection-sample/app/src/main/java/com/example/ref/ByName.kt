package com.example.ref

// 名前の文字列で使われるもの。行末の印は、android-var-to-val（val:）と android-visibility（vis:）の期待する判定
class ByName { // vis: test
    private var byField = 0 // val: review
    private var notNamed = 0 // val: val
    var byGetter = 0 // val: review, vis: review
    fun byMethod() = println(byField + byGetter + notNamed) // vis: review
    fun ordinary() = byMethod() // vis: private
    fun setAlphaX(v: Float) = println(v) // vis: review
    fun setFromXml(v: Float) = println(v) // vis: review
    private var fromTest = 0 // val: review
    private var inComment = 0 // val: val
    private var inAnnotation = 0 // val: val
    private var inTemplate = 0 // val: val
    fun go() { // vis: unused
        var byField = 1 // val: val
        setAlphaX(byField + 0f)
        setFromXml(0f + fromTest + inComment + inAnnotation + inTemplate)
        ordinary()
        ObjectAnimator.ofFloat(this, "alphaX", 0f, 1f)
        javaClass.getDeclaredField("byField")
        javaClass.getMethod("getByGetter")
        javaClass.getMethod("byMethod") // "inComment"
        println("inTemplate ${1 + 1}")
    }
    @Named("inAnnotation") fun named() = Unit // vis: review
    companion object {
        private var staticNamed: ByName? = null // val: review
        private var staticPlain = 0 // val: val
        fun reset(c: Class<*>) = c.getDeclaredField("staticNamed") // vis: unused
    }
}
class LoadedByName // vis: review
private fun load() = Class.forName("com.example.ref.LoadedByName") to LoadedByName()
