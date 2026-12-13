package com.example.app.user

class UserRepository(private val api: UserApi) {
    val cacheSize: Int
        get() = cache.size

    private val cache = mutableMapOf<String, User>()

    fun loadUser(id: String): User = cache.getOrPut(id) { api.fetch(id) }

    fun saveUser(user: User) {
        cache[user.id] = user
    }

    companion object {
        const val MAX_CACHE = 100
        fun create(api: UserApi) = UserRepository(api)
    }
}
