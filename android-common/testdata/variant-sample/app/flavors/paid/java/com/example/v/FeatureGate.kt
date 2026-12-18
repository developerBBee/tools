package com.example.v

import android.content.Context

class FeatureGate {
    fun open(context: Context) {
        PremiumHelper.enable(context)
    }
}
