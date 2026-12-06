package {{package}}.feature.postdetail

import {{package}}.core.model.Post

sealed interface PostDetailUiState {
    data object Loading : PostDetailUiState

    data class Success(val post: Post) : PostDetailUiState

    data object NotFound : PostDetailUiState
}
