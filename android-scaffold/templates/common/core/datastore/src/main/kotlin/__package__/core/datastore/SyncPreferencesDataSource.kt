package {{package}}.core.datastore

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.longPreferencesKey
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import javax.inject.Inject

/** 同期状態などの小さな設定値を DataStore（Preferences）に保存する。 */
class SyncPreferencesDataSource @Inject constructor(
    private val dataStore: DataStore<Preferences>,
) {
    val lastSyncedAt: Flow<Long?> = dataStore.data.map { it[KEY_LAST_SYNCED_AT] }

    suspend fun setLastSyncedAt(epochMillis: Long) {
        dataStore.edit { it[KEY_LAST_SYNCED_AT] = epochMillis }
    }

    private companion object {
        val KEY_LAST_SYNCED_AT = longPreferencesKey("last_synced_at")
    }
}
