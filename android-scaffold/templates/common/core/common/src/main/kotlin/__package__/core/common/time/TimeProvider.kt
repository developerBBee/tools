package {{package}}.core.common.time

import javax.inject.Inject

/** 現在時刻の取得元。テストでは固定値を返す実装に差し替える。 */
fun interface TimeProvider {
    fun currentTimeMillis(): Long
}

class SystemTimeProvider @Inject constructor() : TimeProvider {
    override fun currentTimeMillis(): Long = System.currentTimeMillis()
}
