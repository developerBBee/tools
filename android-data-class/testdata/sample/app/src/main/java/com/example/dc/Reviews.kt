package com.example.dc

import com.google.gson.annotations.SerializedName

interface Api

class Repository(private val api: Api) { // expect: review
    fun load(): String = api.toString()
}

class Amount(val value: Long) { // expect: review
    fun plus(other: Amount) = Amount(value + other.value)
    operator fun minus(other: Amount) = Amount(value - other.value)
}

class Secret private constructor(val token: String) { // expect: review
    companion object {
        fun of(t: String) = Secret(t)
    }
}

open class BaseModel(val id: Long) // skip: open

class Child(id: Long, val name: String) : BaseModel(id) // expect: review

class Bytes(val data: ByteArray, val list: Array<String>) // expect: review

class Handler2(val onClick: (Int) -> Unit) // expect: review

class Many(vararg val items: String) // expect: review

class Mixed(val a: Int) { // expect: review
    val created = System.currentTimeMillis()
}

class Destructure(val a: Int) { // expect: review
    operator fun component1() = a
}

class GsonModel( // expect: ready
    @SerializedName("user_id") val userId: Long,
    @SerializedName("user_name") val userName: String?,
)
