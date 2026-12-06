package {{package}}

import android.os.Bundle
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.updatePadding
import androidx.navigation.fragment.NavHostFragment
import androidx.navigation.ui.AppBarConfiguration
import androidx.navigation.ui.setupWithNavController
import {{package}}.databinding.ActivityMainBinding
import dagger.hilt.android.AndroidEntryPoint

/** 単一 Activity。画面は各 feature の Fragment を Navigation で切り替える。 */
@AndroidEntryPoint
class MainActivity : AppCompatActivity() {
    private lateinit var binding: ActivityMainBinding

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        applyWindowInsets()

        val navHostFragment = binding.navHost.getFragment<NavHostFragment>()
        val navController = navHostFragment.navController
        binding.toolbar.setupWithNavController(navController, AppBarConfiguration(navController.graph))
    }

    private fun applyWindowInsets() {
        ViewCompat.setOnApplyWindowInsetsListener(binding.root) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout(),
            )
            view.updatePadding(left = bars.left, right = bars.right, bottom = bars.bottom)
            binding.appBar.updatePadding(top = bars.top)
            WindowInsetsCompat.CONSUMED
        }
    }
}
