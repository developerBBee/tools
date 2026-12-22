package com.example.v

import com.google.gson.Gson

class TestGsonModel(val id: Int)

fun readTest(json: String) {
    Gson().fromJson(json, TestGsonModel::class.java)
    Gson().fromJson(json, UsedByTest::class.java)
}
