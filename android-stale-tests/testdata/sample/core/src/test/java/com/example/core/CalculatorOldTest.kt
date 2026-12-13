package com.example.core

import org.junit.Assert.assertEquals
import org.junit.Test

class CalculatorOldTest {
    private lateinit var calc: Calculator

    @Test
    fun multiply() {
        calc = Calculator()
        assertEquals(6, calc.multiply(2, 3))
        assertEquals(1, calc.subtract(3, 2))
    }
}
