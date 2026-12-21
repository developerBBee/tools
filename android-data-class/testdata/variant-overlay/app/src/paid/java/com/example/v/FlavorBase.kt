package com.example.v

// paid では値を持つだけのクラス
open class FlavorBase(val id: Int = 0)

class PaidScreen(val a: Int) : FlavorBase()
