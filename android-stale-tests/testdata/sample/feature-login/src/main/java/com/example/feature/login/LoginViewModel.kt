package com.example.feature.login

class LoginViewModel {
    fun login(user: String, password: String): Boolean = user.isNotEmpty() && password.isNotEmpty()
}
