package com.example.vis

import androidx.annotation.VisibleForTesting
import javax.inject.Inject

// メンバーのケース。行末の expect: が期待する判定（印のない宣言は検出しない）。
// expect-internal: は --suggest-internal のときだけ期待する判定
// internal にするには、public の User.use(m: Members) の引数の型に出てくるので要確認
class Members( // expect-internal: review
    val ctorUsedInside: Int, // expect: private
    val ctorUsedOutside: Int, // expect-internal: internal
    private val alreadyPrivate: Int,
    plain: Int,
) {
    val usedInside = plain + ctorUsedInside // expect: private
    var usedOutside = 0 // expect-internal: internal
    internal val internalInside = 1 // expect: private
    protected val protectedInside = 2 // expect: private
    val neverUsed = 3 // expect: unused
    val usedByTestOnly = 4 // expect: test
    @VisibleForTesting
    val visibleForTesting = 5
    @Inject
    lateinit var injected: String // expect: review
    val name = "members" // expect: private
    val title = "t" // expect: private
    val inTemplate = 6 // expect: private
    val ignoredOne = 0 // visibility:ignore

    fun publicApi(): Int = helper() + alreadyPrivate + compute(1) + name.length + title.length // expect-internal: internal
    fun helper(): Int = usedInside + internalInside + protectedInside + TAG.length + internalFactory() // expect-internal: internal
    fun compute(x: Int): Int = x // expect: private
    fun recursiveOnly(n: Int): Int = if (n > 0) recursiveOnly(n - 1) else 0 // expect: unused
    fun calledFromJava() = 1 // expect-internal: internal
    fun onSaveClicked(v: Any) {} // expect-internal: internal
    val boundInLayout = "x" // expect-internal: internal
    fun describe() = "value: $inTemplate ${usedInside + 1}" // expect: unused
    fun publicApi2(): Exposed = Exposed() // expect: unused
    inline fun inlineApi() = inlineHelper() // expect: unused
    fun inlineHelper() = 1 // expect: review

    operator fun plus(o: Members) = this
    override fun toString() = TAG

    companion object {
        const val TAG = "Members" // expect: private
        const val SHARED = 1 // expect-internal: internal
        fun create() = Members(1, 2, 3, 4) // expect-internal: internal
        fun internalFactory() = 0 // expect: private
    }

    class Nested // expect: private
    inner class Exposed // expect: review
    object Holder { // expect: unused
        // x は、別の場所の Point(1, 2).x と名前で区別できないので、外から参照ありとみなす（安全側）
        val x = Nested() // expect-internal: internal
    }
}

class Point( // expect-internal: internal
    val x: Int, // expect-internal: internal
    val y: Int, // expect: unused
)

data class Pair2( // expect: unused
    val first: Int, // expect: review
    val second: Int, // expect: review
) {
    fun sum() = first + second // expect: unused
}
