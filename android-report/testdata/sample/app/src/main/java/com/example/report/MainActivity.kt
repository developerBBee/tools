package com.example.report

import android.os.AsyncTask
import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.ViewModelProviders

// メイン画面
class MainActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        val model = ViewModelProviders.of(this)
        println(model)
        println(Repo().load(1))
        println(label(3))
        println(Deep.check(1, 2, 3))
    }

    // 分岐が多く、複雑度が閾値（14）を超える
    fun label(code: Int): String {
        return when (code) {
            1 -> "one"
            2 -> "two"
            3 -> "three"
            4 -> "four"
            5 -> "five"
            6 -> "six"
            7 -> "seven"
            8 -> "eight"
            9 -> "nine"
            10 -> "ten"
            11 -> "eleven"
            12 -> "twelve"
            13 -> "thirteen"
            14 -> "fourteen"
            15 -> "fifteen"
            else -> "many"
        }
    }

    private fun legacyTask(): AsyncTask<Void, Void, Void>? = null
}
