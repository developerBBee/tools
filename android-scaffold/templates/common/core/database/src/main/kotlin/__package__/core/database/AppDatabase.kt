package {{package}}.core.database

import androidx.room.Database
import androidx.room.RoomDatabase
import {{package}}.core.database.dao.PostDao
import {{package}}.core.database.entity.PostEntity

/**
 * スキーマを変更したら version を上げ、autoMigrations か Migration を追加する。
 * スキーマ JSON は core/database/schemas に出力される（Git 管理する）。
 */
@Database(
    entities = [PostEntity::class],
    version = 1,
    exportSchema = true,
)
abstract class AppDatabase : RoomDatabase() {
    abstract fun postDao(): PostDao
}
