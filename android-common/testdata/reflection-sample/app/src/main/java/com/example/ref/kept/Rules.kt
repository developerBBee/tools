package com.example.ref.kept

class KeptPrefix { // vis: review
    private var a1 = 0 // val: review
}
class Listed { // vis: review
    private var a2 = 0 // val: review
}
class Holder { // vis: private
    private var a3 = 0 // val: val
    class Nested { // vis: review
        private var a4 = 0 // val: review
    }
    private val n = Nested()
}
private val all = listOf(KeptPrefix(), Listed(), Holder())
