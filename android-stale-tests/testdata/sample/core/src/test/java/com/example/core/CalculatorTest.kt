package com.example.core

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test

class CalculatorTest {
    private val calculator = Calculator()

    @Test
    fun add() {
        assertEquals(3, calculator.add(1, 2))
    }
}
