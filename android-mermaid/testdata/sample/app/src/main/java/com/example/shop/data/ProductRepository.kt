package com.example.shop.data

import com.example.core.api.ShopApi
import com.example.core.model.Product
import javax.inject.Inject

interface ProductRepository {
    suspend fun find(id: Long): Product?
}

class ProductRepositoryImpl @Inject constructor(
    private val api: ShopApi,
    private val session: SessionManager,
) : ProductRepository {
    private val cache: MutableMap<Long, Product> = mutableMapOf()

    override suspend fun find(id: Long): Product? = cache[id]
}
