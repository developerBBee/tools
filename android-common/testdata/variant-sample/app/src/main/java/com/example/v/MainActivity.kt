package com.example.v

import android.app.Activity
import android.os.Bundle
import com.example.lib.R as LibR

// メイン画面
class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        FeatureGate().open(this)
        Ads.show()
        title = getString(R.string.app_name)
        getString(LibR.string.lib_tier_label)
    }
}
