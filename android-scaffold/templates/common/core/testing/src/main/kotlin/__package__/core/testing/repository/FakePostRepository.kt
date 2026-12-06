package {{package}}.core.testing.repository

import {{package}}.core.domain.repository.PostRepository
import {{package}}.core.model.Post
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.map

/** テスト用の PostRepository。[refreshError] を設定すると refreshPosts が失敗する。 */
class FakePostRepository : PostRepository {
    private val posts = MutableStateFlow<List<Post>>(emptyList())
    private val lastSyncedAt = MutableStateFlow<Long?>(null)

    var refreshError: Throwable? = null
    var refreshCount = 0
        private set

    fun setPosts(value: List<Post>) {
        posts.value = value
    }

    fun setLastSyncedAt(value: Long?) {
        lastSyncedAt.value = value
    }

    override fun observePosts(): Flow<List<Post>> = posts

    override fun observePost(id: Long): Flow<Post?> = posts.map { list -> list.find { it.id == id } }

    override fun observeLastSyncedAt(): Flow<Long?> = lastSyncedAt

    override suspend fun refreshPosts() {
        refreshCount++
        refreshError?.let { throw it }
    }
}
