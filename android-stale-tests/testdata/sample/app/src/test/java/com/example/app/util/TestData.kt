package com.example.app.util

import com.example.app.user.User

object TestData {
    fun user(id: String = "1") = User(id, "name$id")
}
