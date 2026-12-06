package {{package}}.core.domain.usecase

import {{package}}.core.common.result.suspendRunCatching
import {{package}}.core.domain.repository.PostRepository
import javax.inject.Inject

/** リモートから投稿を同期する。失敗は例外ではなく Result で返す。 */
class RefreshPostsUseCase @Inject constructor(
    private val postRepository: PostRepository,
) {
    suspend operator fun invoke(): Result<Unit> = suspendRunCatching { postRepository.refreshPosts() }
}
