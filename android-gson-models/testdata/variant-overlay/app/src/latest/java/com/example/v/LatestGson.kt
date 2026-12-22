package com.example.v

import com.google.gson.Gson

class LatestModel(val id: Int)

fun readLatest(json: String) = Gson().fromJson(json, LatestModel::class.java)
