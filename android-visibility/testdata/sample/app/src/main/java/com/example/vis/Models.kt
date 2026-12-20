package com.example.vis

import kotlinx.serialization.Serializable

data class Size( // expect: private
    val width: Int, // expect: review
    val height: Int, // expect: review
) {
    fun area() = width * height // expect-internal: internal
}

@Serializable
class Dto( // expect: review
    val id: Int, // expect: review
)

fun useModels() = Size(1, 2).area() + Dto(3).hashCode() // expect-internal: internal
