package {{package}}.core.common.di

import {{package}}.core.common.dispatcher.AppDispatchers
import {{package}}.core.common.dispatcher.Dispatcher
import {{package}}.core.common.time.SystemTimeProvider
import {{package}}.core.common.time.TimeProvider
import dagger.Binds
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers

@Module
@InstallIn(SingletonComponent::class)
object DispatchersModule {
    @Provides
    @Dispatcher(AppDispatchers.IO)
    fun providesIODispatcher(): CoroutineDispatcher = Dispatchers.IO

    @Provides
    @Dispatcher(AppDispatchers.Default)
    fun providesDefaultDispatcher(): CoroutineDispatcher = Dispatchers.Default
}

@Module
@InstallIn(SingletonComponent::class)
interface TimeModule {
    @Binds
    fun bindsTimeProvider(impl: SystemTimeProvider): TimeProvider
}
