package com.example.vv

import androidx.room.Entity
import androidx.room.PrimaryKey
import io.realm.RealmObject

// ライブラリが setter で値を設定するモデル。行末の expect: が期待する判定
open class Dog : RealmObject() {
    var name: String = "" // expect: review
    var age: Int = 0 // expect: review
}

@Entity(tableName = "users")
data class User(
    @PrimaryKey val id: Long,
    var nickname: String, // expect: review
) {
    var note: String = "" // expect: review
}

data class Plain(var x: Int = 0, var y: Int = 0) // expect: public

class Builder {
    var title = "" // expect: public
    var body = ""

    fun build() = Builder().apply { body = "b" }
}

object Singleton {
    var counter = 0
    var flag = false // expect: public
    private var hidden = "" // expect: val

    fun next(): Int = ++counter
}

class Anonymous {
    fun make(): Runnable = object : Runnable {
        var runs = 0
        var unusedState = 1 // expect: public
        override fun run() {
            runs++
        }
    }
}

enum class Mode(var code: Int) { // expect: public
    A(1), B(2);

    var extra = 0
    fun bump() {
        extra += 1
    }
}
