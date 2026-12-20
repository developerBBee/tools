package com.example.v

// main のクラスのメンバーを、ほかのソースセットから使う
class VisShared {
    val usedByFree = 1 // free のコードが使う（free のバリアントでは外から参照あり）
    val usedByOld = 2 // どのバリアントにも入らない src/old だけが使う（安全側に、参照ありとみなす）
    val usedByTestFree = 3 // testFree だけが使う（テストからのみ参照）
    val inner = 4 // このクラスの中だけ（private にできる）

    fun total() = inner
}
