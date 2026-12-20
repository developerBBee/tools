package com.example.vis.text

// 別のパッケージから同じ名前の関数（com.example.core.format）を import して呼ぶファイルがある
fun format(x: Int) = "#$x" // expect: private
fun formatAll(xs: List<Int>) = xs.map { format(it) } // expect: unused
