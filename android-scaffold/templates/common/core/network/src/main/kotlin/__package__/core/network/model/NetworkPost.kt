package {{package}}.core.network.model

import kotlinx.serialization.Serializable

/** API レスポンスの DTO。ドメインモデルへの変換は :core:data で行う。 */
@Serializable
data class NetworkPost(
    val id: Long,
    val userId: Long,
    val title: String,
    val body: String,
)
