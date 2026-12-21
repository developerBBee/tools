package com.example.dc

// コンストラクタへの移動が必要
class Settings { // expect: move
    val theme = "dark"
    val fontSize: Int = 12
    val label: String
        get() = "$theme/$fontSize"
}

class Converted(name: String, age: Int) { // expect: move
    val name = name
    val age = age
}

class LateInit { // expect: move
    val value: String

    init {
        value = "x"
    }
}

class PlainParam(id: Long) // expect: move
