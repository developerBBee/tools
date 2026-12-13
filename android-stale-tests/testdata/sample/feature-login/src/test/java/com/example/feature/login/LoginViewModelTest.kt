package com.example.feature.login

import com.example.feature.login.old.LoginValidator
import org.junit.Assert.assertTrue
import org.junit.Test

class LoginViewModelTest {
    @Test
    fun login() {
        assertTrue(LoginViewModel().login("a", "b"))
        assertTrue(LoginValidator.isValid("a"))
    }
}
