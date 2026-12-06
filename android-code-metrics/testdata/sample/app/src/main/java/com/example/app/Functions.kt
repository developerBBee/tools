@file:Suppress("unused")

package com.example.app

/* コメントの中は数えない /* 入れ子のコメント */ fun fake() { if (a) b } */

// fun commentedOut() { if (a && b) c }

fun topLevel(a: Int, b: String): Int { // expect: topLevel cc=3 nest=1 params=2 lines=6
    if (a > 0 && b.isNotEmpty()) {
        return a
    }
    return b.length
}

fun <T> List<T>.secondOrNull(): T? = if (size > 1) this[1] else null // expect: secondOrNull cc=2 nest=0 params=0 lines=1

fun chained(items: List<String>) = items // expect: chained cc=1 nest=1 params=1 lines=4
    .filter { it.isNotEmpty() }
    .map { it.trim() }
    .sorted()

fun elvis(s: String?): Int = s?.length // expect: elvis cc=2 nest=0 params=1 lines=2
    ?: 0

val afterElvis = 1

fun strings(map: Map<String, String>): String { // expect: strings cc=1 nest=0 params=1 lines=6
    val a = "if (x) { while (y) } && || ?: when"
    val b = "${map["key"]} } { ${if (true) 1 else 2}"
    val c = """raw } { if "quoted" """
    return a + b + c + '{' + '\''
}

fun describe(x: Any, flag: Boolean): String { // expect: describe cc=4 nest=1 params=2 lines=8
    val label = when (x) {
        is Int -> "int"
        is String, is CharSequence -> "text"
        else -> "other"
    }
    return if (flag) label else label.uppercase()
}

fun whenWithLambda(v: Int): (Int) -> Int = when { // expect: whenWithLambda cc=2 nest=2 params=1 lines=4
    v > 0 -> { x -> x + v }
    else -> { x -> x }
}

fun process(items: List<Int>) { // expect: process cc=5 nest=3 params=1 lines=13
    fun helper(i: Int) = i * 2
    for (i in items) {
        try {
            while (i > 0) {
                println(helper(i))
                break
            }
        } catch (e: Exception) {
        }
    }
    items.forEach { if (it > 1) println(it) }
}

fun longSignature( // expect: longSignature cc=1 nest=0 params=6 lines=11
    a: Int,
    b: Int = 3,
    c: (Int) -> Unit = {},
    d: Map<String, List<Int>> = emptyMap(),
    e: Int,
    f: Int,
): Int
{
    return a + b + e + f
}

fun <T : Comparable<T>> copy(src: List<T>, dst: MutableList<in T>) where T : Any { // expect: copy params=2 cc=1
    dst.addAll(src)
}

fun ifElseExpression(a: Int) = // expect: ifElseExpression cc=3 lines=4
    if (a > 0) "plus"
    else if (a < 0) "minus"
    else "zero"

fun empty() {} // expect: empty cc=1 nest=0 params=0 lines=1
