package com.example.lib

import android.content.Context

// app は missingDimensionStrategy で google を選ぶので、どのバリアントにも入らない
object Store {
    fun name(context: Context) = context.getString(R.string.amazon_store)
}
