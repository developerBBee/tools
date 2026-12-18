package com.example.v

import android.app.Activity

// 最新版のお知らせ画面
class LatestFeature : Activity() {
    fun show() {
        getString(R.string.latest_msg)
        setContentView(R.layout.activity_latest)
    }
}
