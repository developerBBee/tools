package com.example.app.ui.main

import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity
import com.example.app.R
import com.example.app.databinding.ActivityMainBinding
import com.example.app.ui.home.HomeFragment

/**
 * メイン画面
 */
class MainActivity : AppCompatActivity() {
    private lateinit var binding: ActivityMainBinding

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        supportFragmentManager.beginTransaction()
            .replace(R.id.container, HomeFragment.newInstance())
            .commit()
    }
}

/** 画面なしの Activity（コードだけで View を組み立てる） */
class ProgrammaticActivity : AppCompatActivity()
