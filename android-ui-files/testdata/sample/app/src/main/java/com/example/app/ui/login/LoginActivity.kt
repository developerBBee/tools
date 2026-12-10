/*
 * Copyright (c) Example
 */
package com.example.app.ui.login

import android.content.Intent
import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity
import com.example.app.R
import com.example.app.ui.main.MainActivity

/**
 * ログイン画面とパスワード再設定画面を兼ねる Activity。
 * 画面遷移はこのクラスでは行わない。
 */
class LoginActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_login)
    }

    // ログインに成功したらメイン画面へ遷移する（クラスの中なので拾わない）
    private fun onSuccess() {
        val text = "R.layout.layout_unused ホーム画面"
        startActivity(Intent(this, MainActivity::class.java))
    }
}
