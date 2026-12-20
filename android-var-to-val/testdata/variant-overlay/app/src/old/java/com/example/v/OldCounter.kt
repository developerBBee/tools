package com.example.v

// どのソースセットにも登録されていない場所（ビルド外）
class OldCounter {
    private var n = 0

    fun reset(s: SharedState) {
        s.mode = 1
    }
}
