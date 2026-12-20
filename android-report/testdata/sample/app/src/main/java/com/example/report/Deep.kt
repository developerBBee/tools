package com.example.report

object Deep {
    // ネストが閾値（4）より深い
    fun check(a: Int, b: Int, c: Int): Boolean {
        if (a > 0) {
            if (b > 0) {
                if (c > 0) {
                    for (i in 0 until a) {
                        if (i == b) {
                            return true
                        }
                    }
                }
            }
        }
        return false
    }
}
