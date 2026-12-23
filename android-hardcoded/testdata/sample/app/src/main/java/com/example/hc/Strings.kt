package com.example.hc

const val EXTRA_ID = "extra_id" // 変数・定数

/* コメントの中 "見ない" 42 */
@Named("api") // expect: string/annotation
class Strings(private val prefs: SharedPreferences, val mode: String = "auto") { // 変数・定数
    private val label = "見出し" // 変数・定数
    val url = "https://example.com/v1" // 変数・定数

    companion object {
        private const val TITLE = "定数の題" // 変数・定数
        private const val KEY = "key" // 変数・定数
    }

    fun logs(n: Int, e: Exception) {
        Log.d("Strings", "読み込み $n") // expect: string/log string/log
        Timber.tag("x").w(e, "失敗しました") // expect: string/log string/log
        logger.info { "遅延" } // expect: string/log
        println("debug") // expect: string/log
        require(n != 0) { "n は 0 以外" } // expect: string/exception
        if (n < 0) throw IllegalArgumentException("負の数です") // expect: string/exception
        error("到達しない") // expect: string/exception
    }

    fun keys(i: Intent, map: Map<String, String>, kind: String) {
        prefs.getString("user_name", null) // expect: string/key
        prefs.getString("user_name", "名無し") // expect: string/key text/arg
        i.putExtra(EXTRA_ID, "value") // expect: string/arg
        map["token"] // expect: string/key
        if (kind == "admin") return // expect: string/compare
        when (kind) {
            "guest" -> return // expect: string/compare
            "会員" -> return // expect: text/compare
        }
        val q = "a\"b\\" // 変数・定数
        val c = '"'
        val nested = "x${map["{"]}y" // expect: string/key
        val dollar = "\$5" // 変数・定数
        val list = listOf("引数") // expect: text/arg
        val pick = if (kind.isEmpty()) "空" else "あり" // 変数・定数
        var title = "題"
        title = "変数への代入"
        this.label2 = "プロパティ"
        val (x, y) = "組" to "み"
        query(sql = "SELECT 2") // expect: string/arg
        query("SELECT 1") // expect: string/arg
        query("無視") // hardcoded:ignore
        // hardcoded:ignore-next-line
        query("次の行も無視", 99)
    }
}

enum class Kind(val code: Int, val title: String) {
    A(10, "種類A"), // expect: named/enum text/enum
    B(20, "b"); // expect: named/enum string/enum

    fun next() = code + 5 // expect: magic/calc
    fun label() = "式の本体" // expect: text/other
    val short: String get() = "getter" // expect: string/other
    fun plain(): String {
        return "戻り値" // expect: text/other
    }
}
