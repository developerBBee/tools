package com.example.lib

// 閾値を超える関数のサンプル（テストでは閾値を小さくして確かめる）
fun deep(a: Int, b: Int, c: Int, d: Int, e: Int, f: Int): Int { // expect: deep cc=8 nest=5 params=6 lines=17
    var r = 0
    if (a > 0) {
        if (b > 0) {
            if (c > 0) {
                if (d > 0) {
                    if (e > 0) {
                        r = 1
                    }
                }
            }
        }
    }
    while (r < f) r++
    r = if (r > 3) r else -r
    return r
}
