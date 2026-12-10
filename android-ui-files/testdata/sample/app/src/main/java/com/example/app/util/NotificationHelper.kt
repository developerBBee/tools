package com.example.app.util

import android.widget.RemoteViews
import com.example.app.R

object NotificationHelper {
    fun build(pkg: String) = RemoteViews(pkg, R.layout.notification_custom)
}

class StringUtil {
    fun trim(s: String) = s.trim()
}
