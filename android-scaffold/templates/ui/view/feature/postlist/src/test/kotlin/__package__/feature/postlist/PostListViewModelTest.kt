package {{package}}.feature.postlist

import {{package}}.core.domain.usecase.GetPostFeedUseCase
import {{package}}.core.domain.usecase.RefreshPostsUseCase
import {{package}}.core.model.Post
import {{package}}.core.testing.repository.FakePostRepository
import {{package}}.core.testing.rule.MainDispatcherRule
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.IOException

@OptIn(ExperimentalCoroutinesApi::class)
class PostListViewModelTest {
    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    private val repository = FakePostRepository()

    private fun createViewModel() = PostListViewModel(
        getPostFeed = GetPostFeedUseCase(repository),
        refreshPosts = RefreshPostsUseCase(repository),
    )

    @Test
    fun `生成時に同期し DB の投稿を表示する`() = runTest {
        val posts = listOf(Post(id = 1, userId = 1, title = "title", body = "body"))
        repository.setPosts(posts)
        repository.setLastSyncedAt(1_000L)

        val viewModel = createViewModel()
        // uiState は購読されている間だけ更新される（WhileSubscribed）
        backgroundScope.launch(UnconfinedTestDispatcher()) { viewModel.uiState.collect() }

        val state = viewModel.uiState.value
        assertEquals(posts, state.posts)
        assertEquals(1_000L, state.lastSyncedAtMillis)
        assertFalse(state.isRefreshing)
        assertEquals(1, repository.refreshCount)
    }

    @Test
    fun `同期に失敗したらエラーを表示し、表示後は消える`() = runTest {
        repository.refreshError = IOException("offline")

        val viewModel = createViewModel()
        backgroundScope.launch(UnconfinedTestDispatcher()) { viewModel.uiState.collect() }

        assertTrue(viewModel.uiState.value.showRefreshError)
        viewModel.onErrorShown()
        assertFalse(viewModel.uiState.value.showRefreshError)
    }
}
