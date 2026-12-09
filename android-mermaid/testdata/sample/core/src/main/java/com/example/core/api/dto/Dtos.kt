package com.example.core.api.dto

import com.google.gson.annotations.SerializedName

data class BaseResponse<T>(
    @SerializedName("status") val status: Int,
    @SerializedName("data") val data: T?,
    val message: String? = null
)

data class ProductDto(
    @SerializedName("product_id") val id: Long,
    val name: String,
    val tags: List<String> = emptyList(),
    val state: ProductState
)

enum class ProductState {
    @SerializedName("on_sale") ON_SALE,
    @SerializedName("sold_out") SOLD_OUT
}

data class OrderRequest(
    @SerializedName("product_id") val productId: Long,
    val quantity: Int,
    val note: String?
)
