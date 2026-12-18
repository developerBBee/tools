package com.example.v

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle

// アップセル画面
class UpsellActivity : Activity() {
    companion object {
        fun start(context: Context, message: String) {
            context.startActivity(Intent(context, UpsellActivity::class.java))
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_upsell)
    }
}
