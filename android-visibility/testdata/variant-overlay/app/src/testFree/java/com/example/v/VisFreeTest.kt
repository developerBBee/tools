package com.example.v

import org.junit.Test

class VisFreeTest {
    @Test
    fun shared() {
        check(VisShared().usedByTestFree == 3)
    }
}
