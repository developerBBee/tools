package {{package}}.core.network.ktor

import {{package}}.core.network.PostNetworkDataSource
import {{package}}.core.network.model.NetworkPost
import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.request.get
import javax.inject.Inject

internal class KtorPostNetworkDataSource @Inject constructor(
    private val client: HttpClient,
) : PostNetworkDataSource {
    override suspend fun getPosts(): List<NetworkPost> = client.get("posts").body()
}
