package com.example.app.util

fun String.capitalizeWords(): String = split(" ").joinToString(" ") { it.replaceFirstChar(Char::uppercase) }

fun isBlankOrNull(s: String?): Boolean = s.isNullOrBlank()
