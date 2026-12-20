package com.example.vis

// トップレベルのケース
fun topUsedInFile() = 1 // expect: private
fun topUsedElsewhere() = topUsedInFile() + TOP_CONST // expect-internal: internal
fun topUnused() = 2 // expect: unused
val topProp = 3 // expect-internal: internal
const val TOP_CONST = 4 // expect: private
typealias Handler = (Int) -> Unit // expect: private
private fun usesHandler(h: Handler) = h(TOP_CONST)
private class PrivateAlready
class FileLocal // expect: private
private fun makeLocal() = FileLocal()
class ExposedLocal // expect: review
fun exposing(): ExposedLocal = ExposedLocal() // expect: unused
internal fun internalTop() = 0 // expect: private
private val usesInternalTop = internalTop()
inline fun publicInline() = inlineTopHelper() // expect: unused
fun inlineTopHelper() = 1 // expect: review
fun main() {}
