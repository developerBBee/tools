package com.example.report

// Cache と互いに参照する（循環依存）
class Repo {
    private val cache = Cache(this)

    fun load(id: Int): String {
        var key = "item-" + id
        return cache.get(key) ?: format(key)
    }

    fun format(key: String): String = "[$key]"
}
