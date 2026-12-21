package com.example.rf

class Counter(var start: Int, private var step: Int) {
    var total = 0
        private set
    internal val limit = 10
    protected val label = "counter"
    @Volatile var flag = false
    @Suppress("MemberVisibilityCanBePrivate") val tag = "t"

    fun next(): Int {
        var result = start + step
        var (a, b) = Pair(result, limit)
        val text = "$label $a $b $flag $total $tag $INNER"
        return if (text.isEmpty()) 0 else result
    }

    fun reset() {
        flag = true
    }

    companion object {
        const val MAX = 100
        const val INNER = 1
        fun create() = Counter(0, 1)
    }
}

fun useCounter(): Int {
    val c = Counter.create()
    return c.next() + c.start + Counter.MAX
}
