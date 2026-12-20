package com.example.v

import org.junit.Test

class VisPaidTest {
    @Test
    fun freeOnly() {
        check(VisFreeOnly().fromPaidTest == 1)
    }
}
