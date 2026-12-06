package {{package}}.core.ui

import android.view.View
import androidx.fragment.app.Fragment
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.viewbinding.ViewBinding
import kotlin.properties.ReadOnlyProperty
import kotlin.reflect.KProperty

/**
 * Fragment の View のライフサイクルに合わせて ViewBinding を保持・破棄する。
 *
 * ```
 * private val binding by viewBinding(FragmentFooBinding::bind)
 * ```
 */
fun <T : ViewBinding> Fragment.viewBinding(bind: (View) -> T): ReadOnlyProperty<Fragment, T> =
    FragmentViewBindingDelegate(bind)

private class FragmentViewBindingDelegate<T : ViewBinding>(
    private val bind: (View) -> T,
) : ReadOnlyProperty<Fragment, T> {
    private var binding: T? = null

    override fun getValue(thisRef: Fragment, property: KProperty<*>): T {
        binding?.let { return it }
        // View が無いとき（onCreateView 前・onDestroyView 後）は viewLifecycleOwner が例外を投げる
        thisRef.viewLifecycleOwner.lifecycle.addObserver(
            object : DefaultLifecycleObserver {
                override fun onDestroy(owner: LifecycleOwner) {
                    binding = null
                }
            },
        )
        return bind(thisRef.requireView()).also { binding = it }
    }
}
