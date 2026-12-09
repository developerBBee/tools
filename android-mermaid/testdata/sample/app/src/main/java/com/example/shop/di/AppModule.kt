package com.example.shop.di

import com.example.core.api.ShopApi
import com.example.shop.data.ProductRepository
import com.example.shop.data.ProductRepositoryImpl
import dagger.Binds
import dagger.Module
import dagger.Provides

@Module
abstract class AppModule {
    @Binds
    abstract fun bindProductRepository(impl: ProductRepositoryImpl): ProductRepository

    companion object {
        @Provides
        fun provideApi(): ShopApi = ApiFactory.create()
    }
}
