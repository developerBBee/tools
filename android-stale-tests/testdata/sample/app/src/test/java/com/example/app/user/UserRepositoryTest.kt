package com.example.app.user

import com.example.app.R
import com.example.app.Status
import com.example.app.util.DateFormatter
import com.example.app.util.capitalizeWords
import com.google.common.truth.Truth.assertThat
import io.mockk.every
import io.mockk.mockk
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

/** 正しくメンテされているテスト。何も検出されないこと */
class UserRepositoryTest {
    private val api: UserApi = mockk()
    private lateinit var repository: UserRepository

    @Before
    fun setUp() {
        repository = UserRepository.create(api)
    }

    @Test
    fun `ユーザーを読み込める`() {
        every { api.fetch("1") } returns User("1", "taro")
        val user = repository.loadUser("1")
        assertEquals("taro", user.name)
        assertThat(user.copy(name = "jiro").name).isEqualTo("jiro")
        assertEquals(1, repository.cacheSize)
        assertTrue(repository.cacheSize <= UserRepository.MAX_CACHE)
    }

    @Test
    fun formatsAndLabels() {
        assertEquals("1", DateFormatter.format(1L))
        assertEquals("yyyy-MM-dd", DateFormatter.PATTERN)
        assertEquals("active", Status.ACTIVE.label())
        assertEquals(2, Status.values().size)
        assertEquals("Hello World", "hello world".capitalizeWords())
        assertNotEquals(0, R.string.app_name)
    }
}
