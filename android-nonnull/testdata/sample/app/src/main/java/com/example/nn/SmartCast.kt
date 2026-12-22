package com.example.nn

// null を確かめたあとの値（スマートキャスト）
private fun afterReturn(a: String?) = println(a) // expect: nonnull
private fun insideIf(a: String?) = println(a) // expect: nonnull
private fun insideElse(a: String?) = println(a) // expect: nonnull
private fun afterElvis(a: String?) = println(a) // expect: nonnull
private fun onlyOr(a: String?) = println(a)
private fun otherBranch(a: String?) = println(a)
private fun notJump(a: String?) = println(a)
private fun conditional(a: String?) = println(a)
private fun shadowed(a: String?) = println(a)
private fun mutable(a: String?) = println(a)
private fun afterBlock(a: String?) = println(a)
private fun whenEntry(a: String?) = println(a)

fun smart(x: String?, y: String?, c: Boolean) {
    if (x != null && c) {
        insideIf(x)
    }
    if (x == null) otherBranch(x) else insideElse(x)
    if (x != null || c) onlyOr(x)
    if (x == null) {
        println()
    }
    notJump(x)
    if (c) if (x == null) return
    conditional(x)
    if (c) {
        if (x == null) return
    }
    afterBlock(x)
    when {
        c -> if (x == null) return
        else -> whenEntry(x)
    }
    if (x == null || c) {
        println()
        return
    }
    afterReturn(x)
    listOf<String?>(null).forEach { x -> shadowed(x) }
    y ?: return
    afterElvis(y)
    var z = y as String?
    if (z != null) mutable(z)
}
