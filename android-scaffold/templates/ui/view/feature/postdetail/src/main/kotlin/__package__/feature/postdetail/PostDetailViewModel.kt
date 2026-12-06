package {{package}}.feature.postdetail

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import {{package}}.core.common.result.AppResult
import {{package}}.core.common.result.asResult
import {{package}}.core.domain.usecase.GetPostUseCase
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import javax.inject.Inject

@HiltViewModel
class PostDetailViewModel @Inject constructor(
    savedStateHandle: SavedStateHandle,
    getPost: GetPostUseCase,
) : ViewModel() {
    /** nav graph の <argument android:name="postId"> / ディープリンクの {postId} から渡される。 */
    private val postId: Long = checkNotNull(savedStateHandle[ARG_POST_ID])

    val uiState: StateFlow<PostDetailUiState> = getPost(postId)
        .asResult()
        .map { result ->
            when (result) {
                AppResult.Loading -> PostDetailUiState.Loading
                is AppResult.Success -> result.data?.let(PostDetailUiState::Success) ?: PostDetailUiState.NotFound
                is AppResult.Error -> PostDetailUiState.NotFound
            }
        }
        .stateIn(
            scope = viewModelScope,
            started = SharingStarted.WhileSubscribed(STOP_TIMEOUT_MILLIS),
            initialValue = PostDetailUiState.Loading,
        )

    internal companion object {
        const val ARG_POST_ID = "postId"
        private const val STOP_TIMEOUT_MILLIS = 5_000L
    }
}
