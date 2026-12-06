package {{package}}.core.network.retrofit

import {{package}}.core.network.model.NetworkPost
import retrofit2.http.GET

internal interface PostApi {
    @GET("posts")
    suspend fun getPosts(): List<NetworkPost>
}
