package com.example.v

class OldNames {
    private val old: String? = "old"
    fun f() {
        SharedNames.byOld = null
    }
}
