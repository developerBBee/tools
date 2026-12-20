package com.example.v

class SharedStateTest {
    fun t() {
        val s = SharedState()
        s.debugName = "test"
        var local = 1
        println(local)
    }
}
