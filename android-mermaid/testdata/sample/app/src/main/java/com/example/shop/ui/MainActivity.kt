package com.example.shop.ui

import android.os.Bundle
import android.util.Log
import com.example.shop.R
import com.example.shop.nav.AppNavigator
import javax.inject.Inject

class MainActivity : BaseActivity() {
    @Inject
    lateinit var navigator: AppNavigator

    private val tag = MainActivity::class.java.simpleName

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Log.d(tag, "onCreate")
        pager.adapter = MainPagerAdapter(supportFragmentManager)
        detailButton.setOnClickListener {
            DetailActivity.start(this, 1L)
        }
        cartButton.setOnClickListener { navigator.openCart(this) }
        settingsButton.setOnClickListener { openSettings() }
        supportFragmentManager.beginTransaction()
            .replace(R.id.container, HomeFragment())
            .commit()
    }
}
