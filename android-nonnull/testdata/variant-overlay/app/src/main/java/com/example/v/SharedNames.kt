package com.example.v

object SharedNames {
    var both: String? = "a"
    var byFree: String? = "a"
    var byOld: String? = "a"
    var byTest: String? = "a"
    fun show(text: String?) = println(text)
    fun label(text: String?) = println(text)
}

fun useShared() {
    SharedNames.both = "b"
    SharedNames.show("main")
    SharedNames.label("main")
    Meter("main").unit
}

class MeterUser(val meter: Meter) {
    val unit: String? = meter.unit
    val size: Int? = meter.size
}
