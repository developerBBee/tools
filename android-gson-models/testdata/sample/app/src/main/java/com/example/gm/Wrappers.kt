package com.example.gm

import com.google.gson.Gson
import com.google.gson.annotations.SerializedName
import com.google.gson.reflect.TypeToken
import com.stanfy.gsonxml.GsonXml
import com.stanfy.gsonxml.GsonXmlBuilder
import org.kxml2.io.KXmlParser
import java.lang.reflect.Type

class ViaClassArg(@SerializedName("id") val id: Int) // expect: confirmed r
class ViaReified(@SerializedName("id") val id: Int) // expect: confirmed r
class ViaReifiedVar(@SerializedName("id") val id: Int) // expect: confirmed r
class ViaReturn(@SerializedName("id") val id: Int) // expect: confirmed r
class ViaNested(@SerializedName("id") val id: Int) // expect: confirmed r
class ViaValue(@SerializedName("id") val id: Int) // expect: confirmed w
class ViaExtension(@SerializedName("id") val id: Int) // expect: confirmed w
class ViaStore(@SerializedName("id") val id: Int) // expect: confirmed rw
class ViaBase(@SerializedName("id") val id: Int) // expect: confirmed r
class ViaInterface(@SerializedName("id") val id: Int) // expect: confirmed r
class ViaNamed(@SerializedName("id") val id: Int) // expect: confirmed r
class Unrelated(val id: Int)

class XmlRoot(@SerializedName("@id") val id: String?, @SerializedName("item") val items: List<XmlItem>?) // expect: confirmed r
class XmlItem(@SerializedName("$") val text: String?) // expect: confirmed r
class XmlDirect(@SerializedName("@id") val id: String?) // expect: confirmed r

object JsonUtil {
    private val gson = Gson()
    fun <T> parse(json: String, clazz: Class<T>): T = gson.fromJson(json, clazz)
    fun <T> parseLater(json: String, clazz: Class<T>): T = parse(json, clazz)
    fun parseType(tag: String = "", type: Type, json: String): Any = gson.fromJson(json, type)
    fun dump(value: Any?): String = gson.toJson(value)
}

inline fun <reified T> String.toObject(): T = Gson().fromJson(this, object : TypeToken<T>() {}.type)
fun Any.toJsonText(): String = Gson().toJson(this)

class XmlReader {
    private val xml: GsonXml = GsonXmlBuilder().setXmlParserCreator { KXmlParser() }.create()
    fun <T> read(text: String, type: Class<T>): T = xml.fromXml(text, type)
    fun direct(text: String) = xml.fromXml(text, XmlDirect::class.java)
}

class Store<T>(private val gson: Gson, private val clazz: Class<T>) {
    fun load(json: String): T = gson.fromJson(json, clazz)
    fun save(value: T): String = gson.toJson(value, clazz)
}

abstract class BaseRepo<T> {
    protected abstract val type: Type
    inline fun <reified R> parse(json: String): R = Gson().fromJson(json, object : TypeToken<R>() {}.type)
}

class BaseRepoImpl : BaseRepo<Unrelated>() {
    override val type: Type get() = String::class.java
    fun load(json: String): ViaBase = parse(json)
}

interface Parser {
    fun <T> decode(text: String, clazz: Class<T>): T
}

class GsonParser : Parser {
    override fun <T> decode(text: String, clazz: Class<T>): T = Gson().fromJson(text, clazz)
}

/** 同じ名前の、Gson と関係のない関数。 */
class OtherParser {
    fun <T> parse(json: String, clazz: Class<T>): T? = clazz.cast(json)
    fun dump(value: Any?): String = value.toString()
}

class Callers(private val parser: Parser, private val other: OtherParser) {
    fun run(json: String, value: ViaValue) {
        JsonUtil.parse(json, ViaClassArg::class.java)
        json.toObject<ViaReified>()
        val typed: ViaReifiedVar = json.toObject()
        JsonUtil.parseLater(json, ViaNested::class.java)
        JsonUtil.parseType(json = json, type = object : TypeToken<List<ViaNamed>>() {}.type)
        JsonUtil.dump(value)
        ViaExtension(1).toJsonText()
        Store(Gson(), ViaStore::class.java).load(json)
        parser.decode(json, ViaInterface::class.java)
        XmlReader().read(json, XmlRoot::class.java)
        other.parse(json, Unrelated::class.java)
        other.dump(Unrelated(1))
        println(typed)
    }

    fun returned(json: String): ViaReturn {
        return json.toObject()
    }
}
