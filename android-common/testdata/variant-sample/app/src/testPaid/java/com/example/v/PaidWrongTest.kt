package com.example.v

import org.junit.Test

// testPaid なのに free にしかないメンバー・クラスを使っている
class PaidWrongTest {
    @Test
    fun wrong() {
        FeatureGate().legacy()
        UpsellActivity::class.java
    }
}
