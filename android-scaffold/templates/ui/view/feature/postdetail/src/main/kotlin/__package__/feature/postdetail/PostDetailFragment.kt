package {{package}}.feature.postdetail

import android.os.Bundle
import android.view.View
import androidx.core.view.isVisible
import androidx.fragment.app.Fragment
import androidx.fragment.app.viewModels
import {{package}}.core.ui.collectOnStarted
import {{package}}.core.ui.viewBinding
import {{package}}.feature.postdetail.databinding.FragmentPostDetailBinding
import dagger.hilt.android.AndroidEntryPoint

@AndroidEntryPoint
class PostDetailFragment : Fragment(R.layout.fragment_post_detail) {
    private val binding by viewBinding(FragmentPostDetailBinding::bind)
    private val viewModel: PostDetailViewModel by viewModels()

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        collectOnStarted(viewModel.uiState, ::render)
    }

    private fun render(state: PostDetailUiState) {
        binding.progress.isVisible = state is PostDetailUiState.Loading
        binding.content.isVisible = state is PostDetailUiState.Success
        binding.notFound.isVisible = state is PostDetailUiState.NotFound
        if (state is PostDetailUiState.Success) {
            binding.title.text = state.post.title
            binding.body.text = state.post.body
        }
    }
}
