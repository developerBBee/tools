package {{package}}.feature.postlist

import android.os.Bundle
import android.text.format.DateUtils
import android.view.View
import androidx.core.view.isVisible
import androidx.fragment.app.Fragment
import androidx.fragment.app.viewModels
import {{package}}.core.navigation.AppDeepLinks
import {{package}}.core.navigation.navigateToDeepLink
import {{package}}.core.ui.collectOnStarted
import {{package}}.core.ui.viewBinding
import {{package}}.feature.postlist.databinding.FragmentPostListBinding
import com.google.android.material.snackbar.Snackbar
import dagger.hilt.android.AndroidEntryPoint

@AndroidEntryPoint
class PostListFragment : Fragment(R.layout.fragment_post_list) {
    private val binding by viewBinding(FragmentPostListBinding::bind)
    private val viewModel: PostListViewModel by viewModels()

    private val adapter = PostAdapter { post ->
        navigateToDeepLink(AppDeepLinks.postDetail(post.id))
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        binding.recyclerView.adapter = adapter
        binding.swipeRefresh.setOnRefreshListener { viewModel.refresh() }

        collectOnStarted(viewModel.uiState, ::render)
    }

    private fun render(state: PostListUiState) {
        adapter.submitList(state.posts)
        binding.swipeRefresh.isRefreshing = state.isRefreshing
        binding.emptyText.isVisible = state.posts.isEmpty() && !state.isRefreshing
        binding.lastSynced.text = state.lastSyncedAtMillis?.let {
            getString(R.string.postlist_last_synced, DateUtils.getRelativeTimeSpanString(it))
        } ?: getString(R.string.postlist_never_synced)

        if (state.showRefreshError) {
            Snackbar.make(binding.root, R.string.postlist_refresh_error, Snackbar.LENGTH_LONG)
                .setAction(R.string.postlist_retry) { viewModel.refresh() }
                .show()
            viewModel.onErrorShown()
        }
    }
}
