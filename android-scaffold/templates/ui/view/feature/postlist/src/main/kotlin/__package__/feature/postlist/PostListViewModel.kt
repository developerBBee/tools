package {{package}}.feature.postlist

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import {{package}}.core.domain.usecase.GetPostFeedUseCase
import {{package}}.core.domain.usecase.RefreshPostsUseCase
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

@HiltViewModel
class PostListViewModel @Inject constructor(
    getPostFeed: GetPostFeedUseCase,
    private val refreshPosts: RefreshPostsUseCase,
) : ViewModel() {
    private val isRefreshing = MutableStateFlow(false)
    private val showRefreshError = MutableStateFlow(false)

    val uiState: StateFlow<PostListUiState> = combine(
        getPostFeed(),
        isRefreshing,
        showRefreshError,
    ) { feed, refreshing, showError ->
        PostListUiState(
            posts = feed.posts,
            lastSyncedAtMillis = feed.lastSyncedAtMillis,
            isRefreshing = refreshing,
            showRefreshError = showError,
        )
    }.stateIn(
        scope = viewModelScope,
        started = SharingStarted.WhileSubscribed(STOP_TIMEOUT_MILLIS),
        initialValue = PostListUiState(isRefreshing = true),
    )

    init {
        refresh()
    }

    fun refresh() {
        if (isRefreshing.value) return
        viewModelScope.launch {
            isRefreshing.value = true
            refreshPosts().onFailure { showRefreshError.value = true }
            isRefreshing.value = false
        }
    }

    fun onErrorShown() {
        showRefreshError.update { false }
    }

    private companion object {
        const val STOP_TIMEOUT_MILLIS = 5_000L
    }
}
