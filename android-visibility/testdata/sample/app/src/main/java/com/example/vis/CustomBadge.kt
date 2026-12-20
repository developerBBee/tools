package com.example.vis

import android.content.Context
import android.view.View

// レイアウト XML の要素名と、データバインディングの属性（app:badgeText → setBadgeText）から使われる
class CustomBadge(context: Context) : View(context) { // expect-internal: internal
    var badgeText = "" // expect-internal: internal
}
