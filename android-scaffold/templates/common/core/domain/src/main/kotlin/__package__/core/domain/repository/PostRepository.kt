package {{package}}.core.domain.repository

import {{package}}.core.model.Post
import kotlinx.coroutines.flow.Flow

/**
 * 投稿データの取得口。実装は :core:data（依存性逆転: domain が interface を持ち、data が実装する）。
 * 画面は常にローカル（DB）を監視し、[refreshPosts] でリモートから同期する（オフラインファースト）。
 */
interface PostRepository {
    fun observePosts(): Flow<List<Post>>

    fun observePost(id: Long): Flow<Post?>

    fun observeLastSyncedAt(): Flow<Long?>

    suspend fun refreshPosts()
}
