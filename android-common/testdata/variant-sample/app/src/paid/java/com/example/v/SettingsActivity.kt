package com.example.v

import android.app.Activity
import android.os.Bundle

// 設定画面（有料版）
class SettingsActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings_paid)
    }
}
