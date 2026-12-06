package {{package}}.core.common.result

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.onStart

/** Flow の読み込み状態を表す。 */
sealed interface AppResult<out T> {
    data object Loading : AppResult<Nothing>

    data class Success<T>(val data: T) : AppResult<T>

    data class Error(val exception: Throwable) : AppResult<Nothing>
}

fun <T> Flow<T>.asResult(): Flow<AppResult<T>> = map<T, AppResult<T>> { AppResult.Success(it) }
    .onStart { emit(AppResult.Loading) }
    .catch { if (it is CancellationException) throw it else emit(AppResult.Error(it)) }

/** suspend 関数を実行し、キャンセル以外の例外を Result.failure にする。 */
@Suppress("TooGenericExceptionCaught")
suspend fun <T> suspendRunCatching(block: suspend () -> T): Result<T> = try {
    Result.success(block())
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    Result.failure(e)
}
