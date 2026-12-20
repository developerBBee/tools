package com.example.report

class Cache(private val repo: Repo) {
    private val map = HashMap<String, String>()

    fun get(key: String): String? = map[key] ?: repo.format(key)
}
