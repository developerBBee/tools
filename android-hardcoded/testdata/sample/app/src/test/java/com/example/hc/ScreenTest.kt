package com.example.hc

class ScreenTest {
    fun title() {
        assertEquals("期待値", screen.title) // expect-test: text/arg
        wait(250) // expect-test: magic/arg
    }
}
