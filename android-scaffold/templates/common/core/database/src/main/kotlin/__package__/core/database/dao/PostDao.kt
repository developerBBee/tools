package {{package}}.core.database.dao

import androidx.room.Dao
import androidx.room.Query
import androidx.room.Upsert
import {{package}}.core.database.entity.PostEntity
import kotlinx.coroutines.flow.Flow

@Dao
interface PostDao {
    @Query("SELECT * FROM posts ORDER BY id")
    fun observeAll(): Flow<List<PostEntity>>

    @Query("SELECT * FROM posts WHERE id = :id")
    fun observeById(id: Long): Flow<PostEntity?>

    @Upsert
    suspend fun upsertAll(posts: List<PostEntity>)
}
