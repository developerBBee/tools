package com.example.app.ui.legacy

import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity
import com.example.app.R as AppR
import kotlinx.android.synthetic.main.activity_legacy.*

// 旧お知らせ画面
class LegacyActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(AppR.layout.activity_legacy)
        title_text.text = "legacy"
    }
}
