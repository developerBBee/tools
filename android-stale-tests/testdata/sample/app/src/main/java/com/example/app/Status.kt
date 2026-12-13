package com.example.app

enum class Status(val code: Int) {
    ACTIVE(1),
    INACTIVE(0);

    fun label(): String = name.lowercase()
}
