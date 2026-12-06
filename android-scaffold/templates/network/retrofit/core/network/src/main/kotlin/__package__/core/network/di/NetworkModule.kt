package {{package}}.core.network.di

import {{package}}.core.network.NetworkConfig
import {{package}}.core.network.PostNetworkDataSource
import {{package}}.core.network.retrofit.PostApi
import {{package}}.core.network.retrofit.RetrofitPostNetworkDataSource
import dagger.Binds
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.logging.HttpLoggingInterceptor
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory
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
    fun providesOkHttpClient(config: NetworkConfig): OkHttpClient = OkHttpClient.Builder()
        .apply {
            if (config.enableLogging) {
                addInterceptor(
                    HttpLoggingInterceptor().setLevel(HttpLoggingInterceptor.Level.BODY),
                )
            }
        }
        .build()

    @Provides
    @Singleton
    fun providesRetrofit(config: NetworkConfig, okHttpClient: OkHttpClient, json: Json): Retrofit =
        Retrofit.Builder()
            .baseUrl(config.baseUrl)
            .client(okHttpClient)
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build()

    @Provides
    @Singleton
    fun providesPostApi(retrofit: Retrofit): PostApi = retrofit.create(PostApi::class.java)
}

@Module
@InstallIn(SingletonComponent::class)
internal interface NetworkBindsModule {
    @Binds
    fun bindsPostNetworkDataSource(impl: RetrofitPostNetworkDataSource): PostNetworkDataSource
}
