package {{package}}.feature.postdetail

import androidx.lifecycle.SavedStateHandle
import {{package}}.core.domain.usecase.GetPostUseCase
import {{package}}.core.model.Post
import {{package}}.core.testing.repository.FakePostRepository
import {{package}}.core.testing.rule.MainDispatcherRule
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class PostDetailViewModelTest {
    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    private val repository = FakePostRepository()

    private fun createViewModel(postId: Long) = PostDetailViewModel(
        savedStateHandle = SavedStateHandle(mapOf(PostDetailViewModel.ARG_POST_ID to postId)),
        getPost = GetPostUseCase(repository),
    )

    @Test
    fun `指定した ID の投稿を表示する`() = runTest {
        val post = Post(id = 1, userId = 1, title = "title", body = "body")
        repository.setPosts(listOf(post))

        val viewModel = createViewModel(postId = 1)
        backgroundScope.launch(UnconfinedTestDispatcher()) { viewModel.uiState.collect() }

        assertEquals(PostDetailUiState.Success(post), viewModel.uiState.value)
    }

    @Test
    fun `投稿が無ければ NotFound`() = runTest {
        val viewModel = createViewModel(postId = 999)
        backgroundScope.launch(UnconfinedTestDispatcher()) { viewModel.uiState.collect() }

        assertEquals(PostDetailUiState.NotFound, viewModel.uiState.value)
    }
}
