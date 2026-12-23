package com.example.gm.api

import com.google.gson.annotations.SerializedName
import retrofit2.Call
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

class ApiEnvelope<T>(@SerializedName("data") val data: T?) // expect: confirmed r
class ApiUser(@SerializedName("id") val id: Int) // expect: confirmed r
class ApiRequest(@SerializedName("id") val id: Int) // expect: confirmed w
class PathValue(val id: Int)

interface Api {
    @GET("users/{id}")
    fun user(@Path("id") id: PathValue): Call<ApiEnvelope<List<ApiUser>>>

    @POST("users")
    suspend fun create(@Body body: ApiRequest)
}

fun retrofit() = retrofit2.Retrofit.Builder().addConverterFactory(retrofit2.converter.gson.GsonConverterFactory.create())
