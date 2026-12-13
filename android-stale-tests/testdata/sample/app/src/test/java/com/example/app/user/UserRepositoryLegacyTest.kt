package com.example.app.user

import com.example.app.R
import com.example.app.util.DateFormatter
import com.example.app.user.cache.UserCache
import io.mockk.mockk
import org.junit.Assert.assertEquals
import org.junit.Test

/** 古いままのテスト。存在しないものを多数参照している */
class UserRepositoryLegacyTest {
    private val api = mockk<UserApi>()
    private val repository = UserRepository(api)

    @Test
    fun fetch() {
        val cache = UserCache()
        val user = repository.fetchUser("1")
        assertEquals("2020-01-01", DateFormatter.formatDate(0L))
        assertEquals(0, R.string.old_title)
        assertEquals(user, UserMapper.map(cache))
    }
}
