package com.example.v

class VisFreeUser {
    fun use() = VisShared().usedByFree + VisMeter().level + VisShared().total()
}
