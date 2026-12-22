package com.example.gm

import com.example.gm.other.Imported
import com.google.gson.Gson
import com.google.gson.JsonDeserializationContext
import com.google.gson.JsonDeserializer
import com.google.gson.JsonElement
import com.google.gson.GsonBuilder
import com.google.gson.TypeAdapter
import com.google.gson.annotations.Expose
import com.google.gson.annotations.JsonAdapter
import com.google.gson.annotations.SerializedName
import com.google.gson.stream.JsonReader
import com.google.gson.stream.JsonWriter

class Root( // expect: confirmed r null,default
    @SerializedName("child") val child: Child?,
    @SerializedName("list") val list: Map<String, List<InMap>>?,
    @SerializedName("imported") val imported: Imported?,
    @SerializedName("nested") val nested: Nested?,
    @SerializedName("kind") val kind: Kind?,
    @SerializedName("alias") val alias: Items?,
    @Transient val skipped: Skipped? = null,
) : Parent() {
    @SerializedName("inferred") val inferred = InferredChild()
    val computed: Computed? get() = null

    class Nested(@SerializedName("id") val id: Int) // expect: confirmed r

    companion object {
        val shared = InCompanion(1)
    }
}

typealias Items = List<AliasItem>

class Child(@SerializedName("deep") val deep: Deep?) // expect: confirmed r
class Deep(@SerializedName("root") val root: Root?) // expect: confirmed r
class InMap(@SerializedName("id") val id: Int) // expect: confirmed r
class AliasItem(@SerializedName("id") val id: Int) // expect: confirmed r
class InferredChild { @SerializedName("id") val id = 0 } // expect: confirmed r
open class Parent { @SerializedName("p") var fromParent: ParentField? = null } // expect: confirmed r default
class ParentField(@SerializedName("id") val id: Int) // expect: confirmed r
enum class Kind { @SerializedName("a") A, B } // expect: confirmed r
class Skipped(val id: Int)
class Computed(val id: Int)
class InCompanion(val id: Int)

/** com.example.gm.other.Imported と同じ単純名のクラス（import しているのは other のほう）。 */
class Holder { class Imported(val wrong: Int) }

open class Shape(@SerializedName("name") val name: String?) // expect: confirmed w
class Circle(@SerializedName("r") val r: Int) : Shape("c") // expect: review w
class Drawing(@SerializedName("shape") val shape: Shape?) // expect: confirmed w

class Money(val amount: Long, val inner: MoneyInner?) // expect: confirmed rw
class MoneyInner(@SerializedName("id") val id: Int) // expect: review rw
class MoneyAdapter : TypeAdapter<Money>() {
    override fun write(out: JsonWriter, value: Money?) { out.nullValue() }
    override fun read(reader: JsonReader): Money? = null
}
@JsonAdapter(PointAdapter::class) class Point(val x: Int) // expect: confirmed r
class PointAdapter : TypeAdapter<Point>() {
    override fun write(out: JsonWriter, value: Point?) { out.nullValue() }
    override fun read(reader: JsonReader): Point? = null
}
class Registered(val x: Int) // expect: confirmed rw
class RegisteredPart(@SerializedName("id") val id: Int) // expect: confirmed r
class RegisteredReader : JsonDeserializer<Registered> {
    override fun deserialize(json: JsonElement, type: java.lang.reflect.Type, context: JsonDeserializationContext): Registered {
        context.deserialize<RegisteredPart>(json, RegisteredPart::class.java)
        return Registered(1)
    }
}

class Leftover(@SerializedName("id") val id: Int, @Expose val part: LeftoverPart?) // expect: annotated - noname
class LeftoverPart(@SerializedName("id") val id: Int) // expect: annotated -
class Hidden(@SerializedName("id") val id: Int) // gson-models:ignore

fun graph(json: String, drawing: Drawing) {
    val gson = GsonBuilder().registerTypeAdapter(Registered::class.java, RegisteredReader())
        .registerTypeAdapter(Money::class.java, MoneyAdapter()).create()
    gson.fromJson(json, Root::class.java)
    gson.toJson(drawing)
    Gson().fromJson(json, Point::class.java)
    gson.fromJson(json, Hidden::class.java)
}
