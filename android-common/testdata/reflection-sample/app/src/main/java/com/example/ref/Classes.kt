package com.example.ref

class PassedClass { // vis: review
    private var passed = 0 // val: review
    fun f() = passed
}
class OnlyTag { // vis: private
    private var tagged = 0 // val: val
    private val tag = OnlyTag::class.java.simpleName
    private val name2 = OnlyTag::class.simpleName
}
class MainActivity : BaseScreen() { // vis: review
    private var inActivity = 0 // val: val
}
open class BaseScreen : AppCompatActivity() // vis: review
@Keep
class KeptByAnnotation { // vis: review
    private var kept = 0 // val: review
}
@Keep internal data class KeptSameLine(private var keptCtor: Int) // val: review, vis: review
@Suppress("unused") class NotKept { // vis: private
    private var free = 0 // val: val
}
private fun use() {
    register(PassedClass::class.java)
    Intent(null, MainActivity::class.java)
    listOf(KeptByAnnotation(), KeptSameLine(1), OnlyTag(), NotKept())
}
