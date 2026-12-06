package {{package}}.core.domain.usecase

import {{package}}.core.domain.repository.PostRepository
import {{package}}.core.model.Post
import kotlinx.coroutines.flow.Flow
import javax.inject.Inject

class GetPostUseCase @Inject constructor(
    private val postRepository: PostRepository,
) {
    operator fun invoke(id: Long): Flow<Post?> = postRepository.observePost(id)
}
