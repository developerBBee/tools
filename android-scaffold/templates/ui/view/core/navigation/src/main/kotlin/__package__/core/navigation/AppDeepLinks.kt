package {{package}}.core.navigation

import android.net.Uri
import androidx.core.net.toUri

/**
 * アプリ内遷移用のディープリンク。遷移先の nav graph（res/navigation 内の XML）の
 * <deepLink app:uri="..."> と同じ形式にする。
 * AndroidManifest に <nav-graph> を書いていないので、外部アプリからは開けない。
 */
object AppDeepLinks {
    private const val BASE = "app://{{plugin_prefix}}"

    /** feature:postdetail の nav graph に対応する。 */
    fun postDetail(postId: Long): Uri = "$BASE/posts/$postId".toUri()
}
