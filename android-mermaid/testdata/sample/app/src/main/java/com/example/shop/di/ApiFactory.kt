package com.example.shop.di

import com.example.core.api.ShopApi
import com.example.shop.BuildConfig
import retrofit2.Retrofit

object ApiFactory {
    fun create(): ShopApi = Retrofit.Builder()
        .baseUrl(BuildConfig.API_URL)
        .build()
        .create(ShopApi::class.java)
}
