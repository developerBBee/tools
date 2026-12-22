package com.example.v

import com.google.gson.Gson

class OldModel(val id: Int)

fun readOld(json: String) {
    Gson().fromJson(json, OldModel::class.java)
    Gson().fromJson(json, UsedByOld::class.java)
}
