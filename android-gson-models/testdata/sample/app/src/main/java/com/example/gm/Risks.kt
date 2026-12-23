package com.example.gm

import com.google.gson.Gson
import com.google.gson.annotations.SerializedName

class NonNullField(@SerializedName("a") val a: String, @SerializedName("n") val n: Int) // expect: confirmed r null
class WithDefault(@SerializedName("a") val a: String?, @SerializedName("n") val n: Int = 7) // expect: confirmed r default
class AllDefault(@SerializedName("a") val a: String = "A", @SerializedName("n") val n: Int = 7) // expect: confirmed r jsonnull
class Late { @SerializedName("a") lateinit var a: String } // expect: confirmed r null
class NoName(val a: String?) // expect: confirmed r noname
class Kept(val a: String?) // expect: confirmed r
open class KeptBase // expect: confirmed r
class KeptChild(val a: String?) : KeptBase() // expect: confirmed r
class KeptNoName(val a: String?) // expect: confirmed r noname
class KeptClassOnly(val a: String?) // expect: confirmed r noname
class WithLazy(@SerializedName("a") val a: String? = null) { val z by lazy { "z" } } // expect: confirmed r shape
class WithFunction(@SerializedName("f") val f: () -> Unit) // expect: confirmed r null,shape
class HasInterface(@SerializedName("i") val i: Iface?) // expect: confirmed r
interface Iface // expect: confirmed r shape
class IfaceImpl(@SerializedName("a") val a: Int) : Iface // expect: review r
sealed class Result { // expect: confirmed r shape
    class Ok(@SerializedName("a") val a: Int) : Result() // expect: review r
    object None : Result() // expect: review r shape
}
class Outer {
    inner class Inside(@SerializedName("a") val a: Int) // expect: confirmed r shape
}
class WriteOnly(@SerializedName("a") val a: String, @SerializedName("n") val n: Int = 7) // expect: confirmed w
open class SharedBase { @SerializedName("a") var a: String = "" } // expect: confirmed r default,null
class NeedsArg(@SerializedName("n") val n: Int) : SharedBase() // expect: confirmed r

fun risks(json: String) {
    val gson = Gson()
    gson.fromJson(json, NonNullField::class.java)
    gson.fromJson(json, WithDefault::class.java)
    gson.fromJson(json, AllDefault::class.java)
    gson.fromJson(json, Late::class.java)
    gson.fromJson(json, NoName::class.java)
    gson.fromJson(json, Kept::class.java)
    gson.fromJson(json, KeptChild::class.java)
    gson.fromJson(json, KeptNoName::class.java)
    gson.fromJson(json, KeptClassOnly::class.java)
    gson.fromJson(json, WithLazy::class.java)
    gson.fromJson(json, WithFunction::class.java)
    gson.fromJson(json, HasInterface::class.java)
    gson.fromJson(json, Result::class.java)
    gson.fromJson(json, Outer.Inside::class.java)
    gson.toJson(WriteOnly(""))
    gson.fromJson(json, NeedsArg::class.java)
    class InFunction(@SerializedName("a") val a: Int) // expect: confirmed w shape
    gson.toJson(InFunction(1))
}
