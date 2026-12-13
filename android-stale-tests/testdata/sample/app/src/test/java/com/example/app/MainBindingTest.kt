package com.example.app

import com.example.app.databinding.ActivityLegacyBinding
import com.example.app.databinding.ActivityMainBinding
import com.example.app.ui.HomeFragmentDirections
import com.example.app.ui.LegacyFragmentDirections
import kotlinx.android.synthetic.main.activity_main.*
import org.junit.Test

class MainBindingTest {
    @Test
    fun bindings() {
        println(ActivityMainBinding::class)
        println(ActivityLegacyBinding::class)
        println(HomeFragmentDirections::class)
        println(LegacyFragmentDirections::class)
    }
}
