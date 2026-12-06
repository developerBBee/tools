package {{package}}.core.data.di

import {{package}}.core.data.repository.OfflineFirstPostRepository
import {{package}}.core.domain.repository.PostRepository
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent

@Module
@InstallIn(SingletonComponent::class)
internal interface DataModule {
    @Binds
    fun bindsPostRepository(impl: OfflineFirstPostRepository): PostRepository
}
