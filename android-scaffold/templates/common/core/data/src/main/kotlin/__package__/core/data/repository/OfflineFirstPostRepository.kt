package {{package}}.core.data.repository

import {{package}}.core.common.dispatcher.AppDispatchers
import {{package}}.core.common.dispatcher.Dispatcher
import {{package}}.core.common.time.TimeProvider
import {{package}}.core.data.mapper.asEntity
import {{package}}.core.data.mapper.asExternalModel
import {{package}}.core.database.dao.PostDao
import {{package}}.core.datastore.SyncPreferencesDataSource
import {{package}}.core.domain.repository.PostRepository
import {{package}}.core.model.Post
import {{package}}.core.network.PostNetworkDataSource
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.withContext
import javax.inject.Inject

/** DB を唯一の情報源（Single Source of Truth）とし、API の結果は DB に書き込んで反映する。 */
internal class OfflineFirstPostRepository @Inject constructor(
    private val postDao: PostDao,
    private val network: PostNetworkDataSource,
    private val syncPreferences: SyncPreferencesDataSource,
    private val timeProvider: TimeProvider,
    @param:Dispatcher(AppDispatchers.IO) private val ioDispatcher: CoroutineDispatcher,
) : PostRepository {
    override fun observePosts(): Flow<List<Post>> =
        postDao.observeAll().map { entities -> entities.map { it.asExternalModel() } }

    override fun observePost(id: Long): Flow<Post?> =
        postDao.observeById(id).map { it?.asExternalModel() }

    override fun observeLastSyncedAt(): Flow<Long?> = syncPreferences.lastSyncedAt

    override suspend fun refreshPosts() = withContext(ioDispatcher) {
        val posts = network.getPosts()
        postDao.upsertAll(posts.map { it.asEntity() })
        syncPreferences.setLastSyncedAt(timeProvider.currentTimeMillis())
    }
}
