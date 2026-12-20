package com.example.vv

// ローカル変数のケース。行末の expect: が期待する判定（印のない var は検出しない）
class Locals {
    fun basic(items: List<String>): Int {
        var total = 0
        var unused = items.size // expect: val
        var label: String = "x" // expect: val
        for (item in items) {
            total += item.length
        }
        var count = 0
        count++
        var down = 10
        --down
        var mult = 2
        mult *= 3
        return total + count + down + mult + unused + label.length
    }

    fun namedArgs() {
        var width = 10 // expect: val
        val r = Rect(width = width, height = 2)
        var height = 3 // expect: val
        draw(r, height = height == 3)
    }

    fun comparisons(x: Int) {
        var a = x // expect: val
        if (a == 1 || a != 2 || a <= 3 || a >= 4) println(a)
    }

    fun templates(): String {
        var n = 0
        var m = 1 // expect: val
        val s = "count=${n++} m=$m and ${"nested ${m}"}"
        var inString = 5 // expect: val
        val t = "inString = 6; inString++"
        return s + t + inString
    }

    fun comments() {
        var c = 1 // expect: val
        // c = 2
        /* c++ */
        println(c)
    }

    fun lambdas(list: List<Int>) {
        var sum = 0
        list.forEach { sum += it }
        var captured = 0 // expect: val
        list.forEach { println(captured) }
        var last = -1
        run { last = list.last() }
        println(sum + last + captured)
    }

    fun shadowed(list: List<Int>) {
        var x = 1 // expect: val
        list.forEach { item ->
            var x = item
            x += 1
            println(x)
        }
        println(x)
    }

    fun indexed() {
        var arr = IntArray(3) // expect: val
        arr[0] = 1
        arr[1]++
        var map = HashMap<String, Int>() // expect: val
        map["a"] = 1
    }

    fun deferred(flag: Boolean): Int {
        var once: Int // expect: val
        once = 5
        var branch: Int // expect: review
        if (flag) {
            branch = 1
        } else {
            branch = 2
        }
        var whenBranch: String // expect: review
        when {
            flag -> whenBranch = "a"
            else -> whenBranch = "b"
        }
        var inLoop: Int
        for (i in 0..3) {
            inLoop = i
        }
        var inLoopNoBrace: Int
        for (i in 0..3) inLoopNoBrace = i
        var inLambda: Int
        run { inLambda = 3 }
        var twice: Int
        twice = 1
        twice = 2
        return once + branch + whenBranch.length + twice
    }

    fun destructuring(p: Pair<Int, Int>) {
        var (a, b) = p // expect: val
        var (c, d) = p
        d = 3
        println(a + b + c + d)
    }

    fun ignored() {
        var keep = 1 // var-to-val:ignore
        // var-to-val:ignore-next-line
        var keep2 = 2
        println(keep + keep2)
    }

    fun thisAssign() {
        var size = 0 // expect: val
        this.size = 3
        println(size)
    }

    var size = 0

    fun tryCatch(): Int {
        var result = 0
        try {
            result = 1
        } catch (e: Exception) {
            result = 2
        }
        return result
    }

    fun whileLoop() {
        var i = 0
        while (i < 3) {
            i += 1
        }
        var j = 0
        do {
            j++
        } while (j < 3)
    }

    fun elvisAndCalls(s: String?) {
        var len = s?.length ?: 0 // expect: val
        var other = 0
        other = len.coerceAtLeast(1)
        println(other)
    }

    fun localFunction() {
        var counter = 0
        fun bump() {
            counter++
        }
        bump()
    }
}

data class Rect(val width: Int, val height: Int)

fun draw(r: Rect, height: Boolean) = println(r.toString() + height)
