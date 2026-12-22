package com.example.ref;

public interface JavaApi {
    @GET("x")
    Call<List<JavaApiItem>> load(@Query("q") String q);
}
