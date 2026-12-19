package com.example.v

import android.app.Activity
import android.os.Bundle

// 一覧画面
class ListActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.item_row)
    }
}
