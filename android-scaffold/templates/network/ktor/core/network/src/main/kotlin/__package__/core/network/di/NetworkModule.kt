package {{package}}.core.network.di

import {{package}}.core.network.NetworkConfig
import {{package}}.core.network.PostNetworkDataSource
import {{package}}.core.network.ktor.KtorPostNetworkDataSource
import dagger.Binds
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import io.ktor.client.HttpClient
import io.ktor.client.engine.okhttp.OkHttp
import io.ktor.client.plugins.contentnegotiation.ContentNegotiation
import io.ktor.client.plugins.defaultRequest
import io.ktor.client.plugins.logging.LogLevel
import io.ktor.client.plugins.logging.Logging
import io.ktor.serialization.kotlinx.json.json
import kotlinx.serialization.json.Json
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
internal object NetworkModule {
    @Provides
    @Singleton
    fun providesJson(): Json = Json {
        ignoreUnknownKeys = true
        explicitNulls = false
    }

    @Provides
    @Singleton
    fun providesHttpClient(config: NetworkConfig, json: Json): HttpClient = HttpClient(OkHttp) {
        expectSuccess = true
        defaultRequest { url(config.baseUrl) }
        install(ContentNegotiation) { json(json) }
        if (config.enableLogging) {
            install(Logging) { level = LogLevel.BODY }
        }
    }
}

@Module
@InstallIn(SingletonComponent::class)
internal interface NetworkBindsModule {
    @Binds
    fun bindsPostNetworkDataSource(impl: KtorPostNetworkDataSource): PostNetworkDataSource
}
