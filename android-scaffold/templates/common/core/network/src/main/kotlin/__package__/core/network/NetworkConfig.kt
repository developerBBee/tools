package {{package}}.core.network

/**
 * 接続先などの設定。値は :app が BuildConfig（flavor / buildType）から作って DI で渡す。
 * こうすることで core:network は flavor を意識しなくて済む。
 */
data class NetworkConfig(
    val baseUrl: String,
    val enableLogging: Boolean,
)
