package com.example.rf

typealias Area = Double

data class Size(val w: Int, val h: Int)

internal fun area(s: Size): Area = (s.w * s.h).toDouble()

class Shapes {
    class Box(val size: Size)

    fun boxArea(): Area {
        var box = Box(Size(2, 3))
        return area(box.size)
    }
}

fun shapes() = Shapes().boxArea()
