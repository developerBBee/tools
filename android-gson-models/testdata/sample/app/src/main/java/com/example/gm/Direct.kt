package com.example.gm

import com.google.gson.Gson
import com.google.gson.GsonBuilder
import com.google.gson.annotations.SerializedName
import com.google.gson.reflect.TypeToken

// 行末の印は「expect」: 区分 向き(r/w/rw/-) [注意]。印のないクラスは、検出しないことを確かめる
class ByClass(@SerializedName("id") val id: Int) // expect: confirmed r
class ByToken(@SerializedName("id") val id: Int) // expect: confirmed r
class ByTokenVar(@SerializedName("id") val id: Int) // expect: confirmed r
class ByTokenWrite(@SerializedName("id") val id: Int) // expect: confirmed w
class ByParameterized(@SerializedName("id") val id: Int) // expect: confirmed r
class ByArray(@SerializedName("id") val id: Int) // expect: confirmed r
class ByAdapter(@SerializedName("id") val id: Int) // expect: confirmed rw
class ByExpected(@SerializedName("id") val id: Int) // expect: review r
class NotUsed(val id: Int)
class OnlyLogged(val id: Int)

class ByVariable(@SerializedName("id") val id: Int) // expect: confirmed w
class ByCall(@SerializedName("id") val id: Int) // expect: confirmed w
class ByProperty(@SerializedName("id") val id: Int) // expect: confirmed w
class ByIt(@SerializedName("id") val id: Int) // expect: confirmed w
class ByList(@SerializedName("id") val id: Int) // expect: confirmed w
class ByFunction(@SerializedName("id") val id: Int) // expect: confirmed w
class ByGeneric(@SerializedName("id") val id: Int) // expect: confirmed w
class ByLambda(@SerializedName("id") val id: Int) // expect: confirmed w
class Box<T>(val content: T)

class Direct(private val injected: Gson, private val held: ByProperty) {
    private val pretty = GsonBuilder().setPrettyPrinting().create()

    fun read(json: String) {
        println(Gson().fromJson(json, ByClass::class.java))
        injected.fromJson<List<ByToken>>(json, object : TypeToken<List<ByToken>>() {}.type)
        val type = object : TypeToken<Map<String, ByTokenVar>>() {}.type
        println(pretty.fromJson<Any>(json, type).toString() + NotUsed::class.java.simpleName)
        println(injected.fromJson<Any>(json, TypeToken.getParameterized(List::class.java, ByParameterized::class.java).type))
        injected.fromJson(json, Array<ByArray>::class.java).forEach { println(it) }
        injected.getAdapter(ByAdapter::class.java).fromJson(json)
    }

    fun unclear(json: String, holder: TypeHolder): ByExpected? {
        val found: ByExpected? = injected.fromJson(json, holder.current())
        return found
    }

    fun write(names: List<ByIt>, box: Box<ByGeneric>) {
        val local = ByVariable(1)
        injected.toJson(local)
        println(OnlyLogged(1))
        injected.toJson(ByCall(1))
        injected.toJson(this.held)
        names.forEach { println(pretty.toJson(it)) }
        injected.toJson(mapOf("a" to listOf(ByList(1))))
        injected.toJson(make())
        injected.toJson(box.content)
        make().let { x -> ByLambda(x.id) }.also { made -> injected.toJson(made) }
        val type = object : TypeToken<ByTokenWrite>() {}.type
        injected.toJson(ByTokenWrite(1), type)
        injected.toJson("text")
        injected.toJson(unknownValue()) // unresolved
    }

    private fun make() = ByFunction(1)
    private fun unknownValue() = System.getProperties().values.first()
}

class TypeHolder {
    fun current(): java.lang.reflect.Type = Any::class.java
}
