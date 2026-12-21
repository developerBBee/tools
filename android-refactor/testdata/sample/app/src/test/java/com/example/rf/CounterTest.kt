package com.example.rf

class CounterTest {
    fun testNext() {
        var c = Counter(1, 2)
        check(c.next() > 0)
    }
}
