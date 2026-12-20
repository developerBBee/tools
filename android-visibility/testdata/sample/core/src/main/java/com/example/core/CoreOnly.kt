package com.example.core

// core の中だけで使う（--suggest-internal のときだけ internal にできると出す）
class CoreOnly { // expect-internal: internal
    fun go() = 1 // expect-internal: internal
}
