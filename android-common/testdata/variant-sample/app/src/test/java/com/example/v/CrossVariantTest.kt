package com.example.v

import org.junit.Test

// src/test は全バリアント共通なのに、free にしかないクラスを使っている
class CrossVariantTest {
    @Test
    fun upsell() {
        UpsellActivity::class.java
    }
}
