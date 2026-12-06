package {{package}}.di

import {{package}}.BuildConfig
import {{package}}.core.network.NetworkConfig
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent

/** flavor / buildType ごとの値を各モジュールへ渡す。 */
@Module
@InstallIn(SingletonComponent::class)
object AppModule {
    @Provides
    fun providesNetworkConfig(): NetworkConfig = NetworkConfig(
        baseUrl = BuildConfig.BASE_URL,
        enableLogging = BuildConfig.DEBUG,
    )
}
