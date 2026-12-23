package com.example.hc

const val LIMIT = 100
const val DAY_MS = 24 * 60 * 60 * 1000L
private val RETRY = 3 // expect: named/value

@Size(max = 20)
class Numbers(val size: Int = 32) { // expect: named/value
    private var timeout = 60 * 1000 // expect: named/value named/value
    val ratio = width * 3 + 7 // expect: magic/calc magic/calc
    private val sizes = listOf(4, 8) // expect: magic/arg magic/arg

    fun conditions(x: Int, list: List<Int>): Int {
        if (x > 50) return -1 // expect: magic/compare
        if (x == -2) return 0 // expect: magic/compare
        for (i in 0..9) use(i) // expect: magic/compare
        when (x) {
            3, 4 -> use(1) // expect: magic/compare magic/compare
            in 5..6 -> use(0) // expect: magic/compare magic/compare
        }
        val a = list[2] // expect: magic/index
        val b = x - 5 // expect: magic/calc
        val c = x * 1.5f // expect: magic/calc
        val mask = x and 0xFF // expect: magic/calc
        val zero = x * 0.0 + 1L
        return 404 // expect: magic/other
    }

    fun args() {
        delay(300) // expect: magic/arg
        connect(host, timeout = 3000) // expect: named/arg
        connect(host, timeout = base * 2) // expect: magic/calc
        delay(5.seconds) // expect: named/unit
        Duration.ofMinutes(15) // expect: named/unit
        view.alpha = 0.5f // expect: named/value
        view.postDelayed({ hide() }, 1_000L) // expect: magic/arg
        repeat(1) { use(12) } // expect: magic/arg
        1.toLong()
        "a".padStart(8) // expect: string/other magic/arg
    }

    override fun hashCode(): Int = 31 * size + 17
}
