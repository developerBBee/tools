package com.example.v

import com.google.gson.Gson

/** free のコードだけが Gson で読む、main のクラス。part の型は、フレーバーごとに別のクラス。 */
class SharedModel(val part: FlavorPart?)
class MainOnly(val id: Int)
class UsedByOld(val id: Int)
class UsedByTest(val id: Int)

fun readMain(json: String) = Gson().fromJson(json, MainOnly::class.java)
