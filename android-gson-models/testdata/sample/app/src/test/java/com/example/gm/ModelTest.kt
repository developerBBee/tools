package com.example.gm

import com.google.gson.Gson
import com.google.gson.annotations.SerializedName

class TestModel(@SerializedName("id") val id: Int) // expect-test: confirmed r

fun testOnly(json: String) {
    Gson().fromJson(json, TestModel::class.java)
}
