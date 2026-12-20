package com.example.v

// paid の level は、paid のクラスの中だけで使う（free のコードからの参照は、同時に存在しないので数えない）
class VisMeter {
    val level = 2

    fun show() = level
}
