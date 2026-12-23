package com.example.ref

import com.google.gson.Gson
import com.google.gson.annotations.SerializedName
import com.google.gson.reflect.TypeToken
import com.stanfy.gsonxml.GsonXmlBuilder

class FromJson( // vis: review
    var id: Int = 0, // val: review, vis: review
    var onLoad: () -> Unit = {},  // val: review, vis: review
) : ParentModel() {
    var child: Child? = null // val: review, vis: review
    var inferred = InferredChild() // val: review, vis: review
    fun show() = println("$id $onLoad $child $inferred")
    companion object {
        private var shared = 0 // val: val
    }
}
open class ParentModel { // vis: review
    private var inherited = 0 // val: review
}
class Child { // vis: review
    private var deep: List<Map<String, GrandChild>> = emptyList() // val: review
}
class GrandChild { // vis: review
    private var leaf = 0 // val: review
}
class InferredChild { // vis: review
    private var inferredLeaf = 0 // val: review
}
class InList { // vis: review
    private var item = 0 // val: review
}
class Reified { // vis: review
    private var reified = 0 // val: review
}
class Annotated { // vis: review
    @SerializedName("a") private var withName = 0 // val: review
    private var withoutName = 0 // val: review
}
class ApiItem { // vis: review
    private var fromApi = 0 // val: review
}
class ApiBody { // vis: review
    private var toApi = 0 // val: review
}
class JavaApiItem {
    private var fromJavaApi = 0 // val: review
}
class XmlModel(var child: XmlChild? = null) { // vis: review, val: review
    fun show() = println(child)
}
class XmlChild { // vis: review
    private var fromXml = 0 // val: review
}
class NotModel { // vis: test
    private var plain = 0 // val: val
    fun f() = println(plain)
}
private interface Api {
    @GET("items/{id}")
    @Headers("Accept: application/json")
    suspend fun items(@Path("id") id: NotModel): Response<List<ApiItem>>
    @POST("items") fun post(@Body body: ApiBody): Call<Unit>
}
private fun parse(gson: Gson) {
    gson.fromJson("{}", FromJson::class.java).show()
    gson.fromJson<List<InList>>("[]", object : TypeToken<List<InList>>() {}.type)
    gson.fromJson<Reified>("{}")
    GsonXmlBuilder().create().fromXml("<a/>", XmlModel::class.java).show()
    listOf(Annotated(), JavaApiItem(), NotModel().f())
}
