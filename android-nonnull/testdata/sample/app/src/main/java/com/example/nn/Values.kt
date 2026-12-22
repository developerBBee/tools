package com.example.nn

// 初期値・代入の値の判定
enum class Mode { ON, OFF }
object Registry { val name = "r" }
class Box(val label: String, val size: Int) {
    val upper: String get() = label.uppercase()
    fun title(): String = label
    fun maybe(): String? = if (size > 0) label else null
    fun copyOf() = Box(label, size)
}
data class Point(val x: Int, val y: Int)
typealias MaybeName = String?

fun platform(): String = System.getProperty("a")

class Values(private val box: Box, private val opt: String?) {
    private val a: String? = "a" // expect: nonnull
    private val b: Int? = 1 // expect: nonnull
    private val c: Int? = -1 + 2 // expect: nonnull
    private val d: String? = null
    private val e: String? = box.label // expect: nonnull
    private val f: String? = box.maybe()
    private val g: String? = box.maybe() ?: "x" // expect: nonnull
    private val h: String? = box.title().trim() // expect: nonnull
    private val i: Box? = Box("b", 1) // expect: nonnull
    private val j: List<String?>? = listOf("a", null) // expect: nonnull
    private val k: String? = opt
    private val l: String? = opt!! // expect: nonnull
    private val m: String? = opt?.trim()
    private val n: String? = opt?.trim().orEmpty() // expect: nonnull
    private val o: Mode? = Mode.ON // expect: nonnull
    private val p: Registry? = Registry // expect: nonnull
    private val q: String? = System.getProperty("q")
    private val r: String? = platform() // expect: nonnull
    private val s: String? = "a${box.maybe()}b" + null // expect: nonnull
    private val t: (() -> Unit)? = { println() } // expect: nonnull
    private val u: () -> String? = { null }
    private val v: String? = box.copyOf().upper // expect: nonnull
    private val w: Boolean? = opt == null || box.size < 3 // expect: nonnull
    private val x: CharSequence? = StringBuilder("a") // expect: nonnull
    private val y: String? = opt as String // expect: nonnull
    private val z: String? = opt as? String
    private val aa: String? = when (box.size) { // expect: nonnull
        1 -> "one"
        2, 3 -> { println(); "some" }
        else -> if (opt != null) "o" else throw IllegalStateException("x")
    }
    private val ab: String? = when (box.size) {
        1 -> "one"
        else -> null
    }
    private val ac: String? = if (box.size > 1) // expect: nonnull
        "x"
    else
        "y"
    private val ad: Map<String, Int>? = mapOf("a" to 1) // expect: nonnull
    private val ae: Int? = ad!!["a"]
    private val af: Runnable? = object : Runnable { override fun run() {} } // expect: nonnull
    private val ag: MaybeName = "alias"
    private val ah: Class<*>? = Box::class.java // expect: nonnull
    private val ai: String? = Box::class.java.simpleName
    private val aj: String? = try { box.label } catch (e: Exception) { "" } // expect: nonnull
    private val ak: String? = try { box.label } catch (e: Exception) { null }
    private val al: String? by lazy { "lazy" }
    private val am: String? get() = "getter" // expect: nonnull
    private val an: String? get() { if (opt == null) return null; return "g" }
    private val ao: String? = box.label.let { it }
    private val ap: String? = box.label.let { "v" } // expect: nonnull
    private val aq: Box? = Box("b", 1).apply { println(size) } // expect: nonnull
    private val ar: String? = "ignored" // nonnull:ignore
    // nonnull:ignore-next-line
    private val at: String? = "ignored"
    private val au: Pair<String, Int?>? = "a" to null // expect: nonnull
    private val av: String? = listOf("a").firstOrNull()
    private val aw: String? = names().first() // expect: nonnull
    private val ax: String? = nullableNames().first()
    private val ay: Mode? = Mode.valueOf("ON")
    val open1: String? = "public" // expect: nonnull

    private fun names(): List<String> = listOf("a")
    private fun nullableNames(): List<String?> = listOf(null)

    private var va: String? = "a" // expect: nonnull
    private var vb: String? = "b"
    private var vc: String? = null
    var vd: String? = "d" // expect: nonnull
    var ve: String? = "e"
    private var vf: Int? // expect: nonnull
    private var vg: String? = "g"
        set(value) { field = value }
    private var vh: String? = "h" // expect: nonnull

    init {
        vf = 3
    }

    fun update(cond: Boolean) {
        va = if (cond) "x" else "y"
        if (cond) vb = null else vb = "b"
        vc = "c"
        vd = box.label
        this.vh += "z"
        Point(1, 2).apply { println(x) }
    }

    fun locals(arg: String, any: Any?, items: List<String>) {
        val la: String? = arg // expect: nonnull
        val lb: String? // expect: nonnull
        if (any == null) lb = "n" else lb = arg
        val lc: String?
        if (any == null) lc = null else lc = arg
        var ld: String? = "a" // expect: nonnull
        listOf(1).forEach { ld = "i$it" }
        var le: String? = "a"
        listOf(1).forEach { le = null }
        for (a in items) {
            val lf: String? = a
            println(lf)
        }
        listOf(opt).forEach { a -> val lg: String? = a; println(lg) }
        val lh: Any? = any
        run {
            val la: String? = null
            println(la)
        }
        // 型を省いた var の型が変わるもの
        val li: String? = "li" // expect: review
        var lj = li
        lj = null
        println("$la $lb $lc $ld $le $lh $lj")
    }

    fun shadow(b: String?) {
        val lk: String? = b
        println(lk)
    }
}

fun outside(v: Values) {
    v.ve = null
    v.vd = "x"
}

val topName: String? = "top" // expect: nonnull
val topAlias: String? = topName
class Gen<T>(t: T) {
    val held: T? = t
    fun <R> conv(r: R): R? = r
}
