package {{package}}.feature.postlist

import {{package}}.core.model.Post

data class PostListUiState(
    val posts: List<Post> = emptyList(),
    val lastSyncedAtMillis: Long? = null,
    val isRefreshing: Boolean = false,
    /** 同期に失敗したことを一度だけ表示するためのフラグ。表示したら onErrorShown() を呼ぶ。 */
    val showRefreshError: Boolean = false,
)
