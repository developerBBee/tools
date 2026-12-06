package com.example.app

import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import androidx.core.content.ContextCompat
import com.example.app.R as AppR
import com.example.app.databinding.ActivityMainBinding

class MainActivity : AppCompatActivity() {
    private lateinit var binding: ActivityMainBinding

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        val alias = getString(AppR.string.alias_string)
        val arr = resources.getStringArray(R.array.languages)
        val q = resources.getQuantityString(R.plurals.items_count, 2, 2)
        setTheme(R.style.Widget_App_Button)
        val w = ContextCompat.getColor(this, android.R.color.white)
        // R.string.string_in_comment_only はコメントなので参照にならない
        val s = "R.string.unused_string は文字列なので参照にならない"
        val lib = getString(com.example.lib.R.string.lib_used)
        val lang = "ja"
        val id = resources.getIdentifier("flag_" + lang, "drawable", packageName)
        val custom = CustomNameBinding.inflate(layoutInflater)
        val viewId = R.id.hello
    }

    override fun onCreateOptionsMenu(menu: android.view.Menu): Boolean {
        menuInflater.inflate(R.menu.main_menu, menu)
        return true
    }
}

@Composable
fun Title() {
    Text(stringResource(R.string.compose_title))
}
