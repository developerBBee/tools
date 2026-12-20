package com.example.v

// free と paid に同じ完全修飾名のクラスがある。free の value は再代入あり
class Meter {
    var value = 0
    fun bump() {
        value++
    }
}
