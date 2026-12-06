package {{package}}.core.data.repository

import app.cash.turbine.test
import {{package}}.core.database.dao.PostDao
import {{package}}.core.database.entity.PostEntity
import {{package}}.core.datastore.SyncPreferencesDataSource
import {{package}}.core.model.Post
import {{package}}.core.network.PostNetworkDataSource
import {{package}}.core.network.model.NetworkPost
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import io.mockk.just
import io.mockk.runs
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

class OfflineFirstPostRepositoryTest {
    private val testDispatcher = StandardTestDispatcher()
    private val postDao = mockk<PostDao>()
    private val network = mockk<PostNetworkDataSource>()
    private val syncPreferences = mockk<SyncPreferencesDataSource>()

    private val repository = OfflineFirstPostRepository(
        postDao = postDao,
        network = network,
        syncPreferences = syncPreferences,
        timeProvider = { NOW },
        ioDispatcher = testDispatcher,
    )

    @Test
    fun `DB の内容をドメインモデルに変換して流す`() = runTest(testDispatcher) {
        every { postDao.observeAll() } returns flowOf(listOf(PostEntity(1, 2, "title", "body")))

        repository.observePosts().test {
            assertEquals(listOf(Post(1, 2, "title", "body")), awaitItem())
            awaitComplete()
        }
    }

    @Test
    fun `同期すると API の結果を DB に保存し同期時刻を記録する`() = runTest(testDispatcher) {
        coEvery { network.getPosts() } returns listOf(NetworkPost(1, 2, "title", "body"))
        coEvery { postDao.upsertAll(any()) } just runs
        coEvery { syncPreferences.setLastSyncedAt(any()) } just runs

        repository.refreshPosts()

        coVerify { postDao.upsertAll(listOf(PostEntity(1, 2, "title", "body"))) }
        coVerify { syncPreferences.setLastSyncedAt(NOW) }
    }

    @Test
    fun `API が失敗したら DB も同期時刻も更新しない`() = runTest(testDispatcher) {
        coEvery { network.getPosts() } throws IOException("offline")

        val result = runCatching { repository.refreshPosts() }

        assertTrue(result.exceptionOrNull() is IOException)
        coVerify(exactly = 0) { postDao.upsertAll(any()) }
        coVerify(exactly = 0) { syncPreferences.setLastSyncedAt(any()) }
    }

    private companion object {
        const val NOW = 1_700_000_000_000L
    }
}
