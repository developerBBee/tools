package {{package}}.core.model

/** アプリ全体で使うドメインモデル。Android / ライブラリに依存させない。 */
data class Post(
    val id: Long,
    val userId: Long,
    val title: String,
    val body: String,
)
