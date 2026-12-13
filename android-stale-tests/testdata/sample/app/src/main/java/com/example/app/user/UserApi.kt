package com.example.app.user

interface UserApi {
    fun fetch(id: String): User
}
