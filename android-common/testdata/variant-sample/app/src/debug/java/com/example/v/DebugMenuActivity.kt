package com.example.v

import android.app.Activity
import android.os.Bundle

// デバッグメニュー画面
class DebugMenuActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_debug_menu)
        Util.one()
    }
}
