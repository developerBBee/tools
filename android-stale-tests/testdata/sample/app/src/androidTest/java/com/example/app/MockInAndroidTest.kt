package com.example.app

import com.example.app.user.UserApi
import io.mockk.mockk
import org.junit.Test

class MockInAndroidTest {
    @Test
    fun mock() {
        mockk<UserApi>()
    }
}
