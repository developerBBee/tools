package com.example.v

class Meter(val name: String?) {
    val unit: String = "m"
    val size: Int = 1
}

fun freeOnly() {
    SharedNames.byFree = null
    SharedNames.show(null)
    Meter(null)
}
