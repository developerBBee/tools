package com.example.nn

import com.google.gson.Gson
import com.google.gson.annotations.SerializedName

// Gson などのデシリアライズ
class ApiUser(
    @SerializedName("name") val name: String?, // expect: review
    val address: Address? // expect: review
) {
    val count: Int? = 0 // expect: review
    val title: String = ""
    val total: Int = 0
    companion object {
        private val KEY: String? = "k" // expect: nonnull
    }
}
class Address(val city: String, val zip: String?) // expect: review

class Screen(private val user: ApiUser) {
    private val title: String? = user.title // expect: review
    private val total: Int? = user.total // expect: nonnull
    private val safe: String? = user.title ?: "" // expect: nonnull
    private val name: String? = user.name
    private val parsed: ApiUser? = Gson().fromJson("{}", ApiUser::class.java)
    fun city(a: Address): String? = a.city // expect: review
    fun show(t: String?) = println(t) // expect: review
    fun bind() {
        val local = user.title
        show(local)
        ApiUser("a", Address("c", "z"))
    }
}

@Entity
class Row(
    val key: String? // expect: review
)
fun rows() = Row("k")
