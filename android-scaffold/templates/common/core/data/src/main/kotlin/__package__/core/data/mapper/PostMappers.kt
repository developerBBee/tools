package {{package}}.core.data.mapper

import {{package}}.core.database.entity.PostEntity
import {{package}}.core.model.Post
import {{package}}.core.network.model.NetworkPost

internal fun NetworkPost.asEntity() = PostEntity(
    id = id,
    userId = userId,
    title = title,
    body = body,
)

internal fun PostEntity.asExternalModel() = Post(
    id = id,
    userId = userId,
    title = title,
    body = body,
)
