package com.example.core.api.dto;

import com.google.gson.annotations.SerializedName;

public class UserDto {
    @SerializedName("user_id")
    public int id;
    public String name;
    public transient String localOnly;
    public static final int VERSION = 1;
}
