package {{package}}.core.network

import {{package}}.core.network.model.NetworkPost

/** API 通信の窓口。通信ライブラリ（Retrofit / Ktor）は実装側に閉じ込める。 */
interface PostNetworkDataSource {
    suspend fun getPosts(): List<NetworkPost>
}
