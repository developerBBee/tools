package com.example.v

class SharedNamesTest {
    private val fixture: String? = "f"
    fun test() {
        SharedNames.byTest = null
        SharedNames.label(null)
    }
}
