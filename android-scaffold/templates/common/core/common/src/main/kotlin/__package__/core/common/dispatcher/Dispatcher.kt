package {{package}}.core.common.dispatcher

import javax.inject.Qualifier

/** テストで差し替えられるよう、CoroutineDispatcher は直接参照せず DI で受け取る。 */
@Qualifier
@Retention(AnnotationRetention.RUNTIME)
annotation class Dispatcher(val dispatcher: AppDispatchers)

enum class AppDispatchers {
    Default,
    IO,
}
