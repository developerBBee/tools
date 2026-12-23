package com.example.v

import com.google.gson.Gson

class FlavorPart(val inner: FreeInner?)
class FreeInner(val id: Int)

fun readShared(json: String) = Gson().fromJson(json, SharedModel::class.java)
