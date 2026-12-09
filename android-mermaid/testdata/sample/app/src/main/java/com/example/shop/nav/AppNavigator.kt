package com.example.shop.nav

import android.app.Activity
import android.content.Intent
import com.example.shop.ui.CartActivity
import javax.inject.Inject

// 独自の Navigator
class AppNavigator @Inject constructor() {
    fun openCart(activity: Activity) {
        activity.startActivity(Intent(activity, CartActivity::class.java))
    }
}
