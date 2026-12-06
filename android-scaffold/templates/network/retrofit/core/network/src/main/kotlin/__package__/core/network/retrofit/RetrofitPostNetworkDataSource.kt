package {{package}}.core.network.retrofit

import {{package}}.core.network.PostNetworkDataSource
import {{package}}.core.network.model.NetworkPost
import javax.inject.Inject

internal class RetrofitPostNetworkDataSource @Inject constructor(
    private val api: PostApi,
) : PostNetworkDataSource {
    override suspend fun getPosts(): List<NetworkPost> = api.getPosts()
}
