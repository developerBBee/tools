package {{package}}.core.model

/** 投稿一覧と、最後に同期した時刻（未同期なら null）。 */
data class PostFeed(
    val posts: List<Post>,
    val lastSyncedAtMillis: Long?,
)
