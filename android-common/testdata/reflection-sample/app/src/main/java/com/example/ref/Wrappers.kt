package com.example.ref

import com.google.gson.Gson
import com.stanfy.gsonxml.GsonXml

// fromJson などを包んだ関数・クラスの呼び出し元で渡しているクラスも、JSON などのモデルとみなす
class Wrapped(var child: WrappedChild? = null) { // vis: review, val: review
    fun show() = println(child)
}
class WrappedChild { // vis: review
    private var wrappedLeaf = 0 // val: review
}
class ByVariable { // vis: review
    private var byVariable = 0 // val: review
}
class ByStore { // vis: review
    private var byStore = 0 // val: review
}
class Ignored { // vis: review
    private val part = IgnoredPart()
    fun show() = println(part)
}
class IgnoredPart { // vis: private
    private var notModel = 0 // val: val
    override fun toString() = "$notModel"
}
private class XmlWrapper(private val xml: GsonXml) {
    fun <T> load(text: String, clazz: Class<T>): T? = try {
        xml.fromXml(text, clazz)
    } catch (e: IllegalStateException) {
        null
    }
}
private inline fun <reified T> Gson.readAs(text: String): T = fromJson(text, T::class.java)
private class Store<T>(private val gson: Gson, private val clazz: Class<T>) {
    fun load(text: String): T = gson.fromJson(text, clazz)
}
/** 名前と引数の数は同じだが、JSON と関係のない関数 */
private class Loader {
    fun <T> load(name: String, clazz: Class<T>): T? = clazz.cast(name)
}
private fun useWrappers(wrapper: XmlWrapper, loader: Loader, gson: Gson) {
    wrapper.load("<a/>", Wrapped::class.java)?.show()
    val item: ByVariable = gson.readAs("{}")
    val stored = Store(gson, ByStore::class.java).load("{}")
    loader.load("x", Ignored::class.java)?.show()
    println("$item $stored")
}
