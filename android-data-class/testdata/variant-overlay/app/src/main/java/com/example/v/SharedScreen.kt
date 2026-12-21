package com.example.v

// free では Activity を継承するので候補にしない（どれかのバリアントで当たれば外す）
class SharedScreen(val a: Int) : FlavorBase()

class Coordinates(val lat: Double, val lng: Double)
