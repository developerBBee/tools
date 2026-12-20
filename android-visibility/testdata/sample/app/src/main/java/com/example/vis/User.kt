package com.example.vis

// Members を使う側
class User { // expect: unused
    fun use(m: Members): Int { // expect: unused
        m.usedOutside = m.ctorUsedOutside
        m.onSaveClicked(m)
        return m.publicApi() + Members.SHARED + Members.create().helper() + Point(1, 2).x
    }

    // 引数の name は Members.name ではない
    fun shadow(name: String) = name.length // expect: unused

    // Other の companion の TAG は Members.TAG ではない
    fun tag() = Other.TAG // expect: unused
}

// ownerOf（public）の引数の型なので、private にするには ownerOf も狭める必要がある
class Other( // expect: review
    val title: String, // expect: private
) {
    fun show() = title // expect: unused

    companion object {
        const val TAG = "Other" // expect-internal: internal
    }
}

fun ownerOf(o: Other) = o // expect: unused
