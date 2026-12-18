package com.example.v

import android.app.Activity
import android.os.Bundle

// 旧メイン画面（どのソースセットにも登録されていない）
class OldScreenActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
    }
}
