package com.example.v

import android.content.Context
import android.os.AsyncTask

// 無料版の機能制限
class FeatureGate {
    fun open(context: Context) {
        UpsellActivity.start(context, context.getString(R.string.upsell_msg))
    }

    @Suppress("DEPRECATION")
    fun legacy() {
        object : AsyncTask<Void, Void, Void>() {
            override fun doInBackground(vararg params: Void?): Void? = null
        }
    }
}
