package com.example.core.api;

import com.example.core.api.dto.UserDto;
import java.util.List;
import retrofit2.Call;
import retrofit2.http.GET;
import retrofit2.http.Path;
import retrofit2.http.Query;

public interface LegacyApi {
    @GET(ApiPaths.USERS + "/{id}")
    Call<UserDto> getUser(@Path("id") int userId);

    @GET("users?sort=desc")
    Call<List<UserDto>> listUsers(@Query("limit") Integer limit);
}
