package {{package}}.core.domain.usecase

import {{package}}.core.domain.repository.PostRepository
import {{package}}.core.model.PostFeed
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import javax.inject.Inject

/** 投稿一覧と最終同期時刻を 1 つのモデルにまとめて返す。 */
class GetPostFeedUseCase @Inject constructor(
    private val postRepository: PostRepository,
) {
    operator fun invoke(): Flow<PostFeed> = combine(
        postRepository.observePosts(),
        postRepository.observeLastSyncedAt(),
    ) { posts, lastSyncedAt ->
        PostFeed(posts = posts, lastSyncedAtMillis = lastSyncedAt)
    }
}
