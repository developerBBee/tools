package com.example.core.api

import com.example.core.api.dto.BaseResponse
import com.example.core.api.dto.OrderRequest
import com.example.core.api.dto.ProductDto
import okhttp3.MultipartBody
import okhttp3.ResponseBody
import retrofit2.Call
import retrofit2.Response
import retrofit2.http.*

interface ShopApi {
    @GET("products/{id}")
    suspend fun getProduct(@Path("id") id: Long): ProductDto

    @GET("products")
    fun searchProducts(
        @Query("q") query: String,
        @Query("page") page: Int?,
        @Header("X-Locale") locale: String
    ): Call<BaseResponse<List<ProductDto>>>

    @Headers("Accept: application/json", "X-Api-Version: 2")
    @POST("orders")
    suspend fun createOrder(@Body body: OrderRequest): Response<Unit>

    @FormUrlEncoded
    @POST("auth/login")
    suspend fun login(@Field("user") user: String, @Field("password") password: String): BaseResponse<String>

    @Multipart
    @PUT("users/{id}/avatar")
    suspend fun uploadAvatar(@Path("id") id: Long, @Part file: MultipartBody.Part): ResponseBody

    @HTTP(method = "DELETE", path = "orders/{id}", hasBody = true)
    suspend fun cancelOrder(@Path("id") id: Long, @Body reason: OrderRequest)

    @GET
    suspend fun download(@Url url: String): ResponseBody
}
