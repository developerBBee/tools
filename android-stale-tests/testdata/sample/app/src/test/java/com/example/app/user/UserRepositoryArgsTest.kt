package com.example.app.user

import io.mockk.every
import io.mockk.mockk
import org.junit.Assert.assertEquals
import org.junit.Test

/** 宣言の引数が変わったのに追従していないテスト（User に age があった・loadUser に force があったころのまま） */
class UserRepositoryArgsTest {
    private val api: UserApi = mockk()
    private val repository: UserRepository = UserRepository(api)

    @Test
    fun load() {
        every { api.fetch("1") } returns User("1", "Taro", 20)
        val user = repository.loadUser("1", force = true)
        assertEquals(User(id = "1", userName = "Taro"), user)
    }

    @Test
    fun create() {
        val repo = UserRepository.create()
        repo.saveUser(User("2", "Hanako"))
    }
}
