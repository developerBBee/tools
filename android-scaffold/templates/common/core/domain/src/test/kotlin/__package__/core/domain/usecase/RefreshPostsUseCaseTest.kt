package {{package}}.core.domain.usecase

import {{package}}.core.testing.repository.FakePostRepository
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.result.shouldBeFailure
import io.kotest.matchers.result.shouldBeSuccess
import io.kotest.matchers.shouldBe
import io.kotest.matchers.types.shouldBeInstanceOf
import java.io.IOException

class RefreshPostsUseCaseTest : FunSpec({
    lateinit var repository: FakePostRepository
    lateinit var useCase: RefreshPostsUseCase

    beforeTest {
        repository = FakePostRepository()
        useCase = RefreshPostsUseCase(repository)
    }

    test("同期に成功したら success を返す") {
        useCase().shouldBeSuccess()
        repository.refreshCount shouldBe 1
    }

    test("同期中の例外は failure として返す") {
        repository.refreshError = IOException("offline")

        useCase().shouldBeFailure { it.shouldBeInstanceOf<IOException>() }
    }
})
