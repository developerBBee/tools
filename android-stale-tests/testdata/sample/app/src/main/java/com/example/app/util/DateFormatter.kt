package com.example.app.util

object DateFormatter {
    const val PATTERN = "yyyy-MM-dd"

    fun format(timestamp: Long): String = timestamp.toString()
}
