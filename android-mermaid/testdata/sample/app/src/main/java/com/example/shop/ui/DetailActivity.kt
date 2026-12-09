package com.example.shop.ui

import android.content.Context
import android.content.Intent
import androidx.activity.result.contract.ActivityResultContracts

class DetailActivity : BaseActivity() {
    private val editLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { }

    fun onEdit() {
        editLauncher.launch(Intent(this, EditActivity::class.java))
    }

    companion object {
        private const val EXTRA_ID = "id"

        fun start(context: Context, id: Long) {
            context.startActivity(Intent(context, DetailActivity::class.java).putExtra(EXTRA_ID, id))
        }
    }
}
