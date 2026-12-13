package com.example.core

import org.junit.Assert.assertEquals
import org.junit.Test

class CoreInstrumentedTest {
    @Test
    fun add() {
        assertEquals(2, Calculator().add(1, 1))
    }
}
