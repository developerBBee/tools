package com.example.ref

// テストからは、文字列だけを数える（mock に渡すクラスは関係がない）
class ByNameTest {
    fun t() {
        ByName::class.java.getDeclaredField("fromTest")
        mock(NotModel::class.java)
    }
}
