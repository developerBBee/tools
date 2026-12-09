package com.example.app.ui.common

import android.content.Context
import android.util.AttributeSet
import android.widget.FrameLayout
import com.example.app.R

// 共通ヘッダー（画面上部）
class HeaderView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : FrameLayout(context, attrs) {
    init {
        inflate(context, R.layout.view_header_content, this)
    }
}
