package com.example.report

import org.junit.Assert.assertEquals
import org.junit.Test

class RepoTest {
    @Test
    fun format() {
        assertEquals("[a]", Repo().format("a"))
    }
}
