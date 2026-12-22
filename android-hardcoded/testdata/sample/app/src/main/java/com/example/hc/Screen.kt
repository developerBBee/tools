package com.example.hc

// 画面に出る文字列のケース。行末の印: 判定/用途（同じ行に複数あるときは空白で区切る）
class Screen(private val view: TextView, private val ctx: Context) {
    fun views(name: String, n: Int) {
        view.text = "こんにちは" // expect: ui/ui
        view.setText("Hello") // expect: ui/ui
        view.hint = "名前: $name" // expect: ui/ui
        view.text = "$name" // 変数だけ
        view.text = "" // 空
        view.text = " - " // expect: string/ui
        view.text = if (n > 10) "多い" else "少ない" // expect: magic/compare ui/ui ui/ui
        view.text = String.format("%d 件", n) // expect: ui/ui
        view.setText(R.string.hello)
        view.text = "合計: ${money(n, "yen")} 円" // expect: ui/ui string/arg
        view.text = getString(R.string.a) +
            "続き" // expect: ui/ui
        view.text = when (n) {
            5 -> "五" // expect: magic/compare ui/ui
            else -> "他" // expect: ui/ui
        }
        view.apply { text = "適用" } // expect: ui/ui
        view.tag = "header" // 変数・定数
    }

    fun dialogs() {
        Toast.makeText(ctx, "保存しました", Toast.LENGTH_SHORT).show() // expect: ui/ui
        Snackbar.make(view, "削除しました", Snackbar.LENGTH_LONG)  // expect: ui/ui
            .setAction("元に戻す") { undo() } // expect: ui/ui
            .show()
        AlertDialog.Builder(ctx)
            .setTitle("確認") // expect: ui/ui
            // expect-next: ui/ui
            .setMessage("""
                本当に
                削除しますか""".trimIndent())
            .setPositiveButton("OK") { _, _ -> } // expect: ui/ui
            .show()
        Intent().setAction("com.example.OPEN") // expect: string/key
        showBanner("独自の関数") // expect: text/arg
    }
}

@Composable
fun Greeting(name: String, modifier: Modifier = Modifier) {
    Text("ようこそ $name") // expect: ui/ui
    Text(text = "Title", fontSize = 18.sp, modifier = Modifier.padding(16.dp)) // expect: ui/ui named/unit named/unit
    Icon(Icons.Default.Add, contentDescription = "追加") // expect: ui/ui
    MyButton(contentDescription = "閉じる", tag = "close") // expect: ui/ui string/arg
    TextField(value = name, label = { Text("氏名") }) // expect: ui/ui
}
