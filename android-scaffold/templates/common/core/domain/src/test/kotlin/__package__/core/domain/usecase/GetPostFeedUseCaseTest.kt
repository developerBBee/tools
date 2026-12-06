package {{package}}.core.domain.usecase

import {{package}}.core.model.Post
import {{package}}.core.model.PostFeed
import {{package}}.core.testing.repository.FakePostRepository
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import kotlinx.coroutines.flow.first

class GetPostFeedUseCaseTest : FunSpec({
    lateinit var repository: FakePostRepository
    lateinit var useCase: GetPostFeedUseCase

    beforeTest {
        repository = FakePostRepository()
        useCase = GetPostFeedUseCase(repository)
    }

    test("投稿と最終同期時刻をまとめて返す") {
        val posts = listOf(Post(id = 1, userId = 1, title = "title", body = "body"))
        repository.setPosts(posts)
        repository.setLastSyncedAt(1_000L)

        useCase().first() shouldBe PostFeed(posts, 1_000L)
    }

    test("未同期なら最終同期時刻は null") {
        useCase().first() shouldBe PostFeed(emptyList(), null)
    }
})
