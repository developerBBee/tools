package com.example.gm.other

/** Gson 以外のライブラリの、同じ名前の関数（どれも検出しない）。 */
class MoshiModel(val id: Int)
class FakeAdapter<T> { fun fromJson(json: String): T? = null; fun toJson(value: T): String = "" }
class FakeMoshi { fun <T> adapter(type: Class<T>): FakeAdapter<T> = FakeAdapter() }
annotation class SerializedName(val value: String)
class OwnAnnotation(@SerializedName("a") val a: Int)

fun moshi(json: String) {
    val adapter = FakeMoshi().adapter(MoshiModel::class.java)
    adapter.fromJson(json)
    adapter.toJson(MoshiModel(1))
}
