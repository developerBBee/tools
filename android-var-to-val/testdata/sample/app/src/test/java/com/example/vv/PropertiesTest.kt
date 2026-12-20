package com.example.vv

// テストからの代入も再代入として数える（--include-tests がなくても）
class PropertiesTest {
    fun setUp() {
        Singleton.counter = 0
        val b = Builder()
        b.body = "x"
        var testLocal = 1 // expect-test: val
        println(testLocal)
    }
}
