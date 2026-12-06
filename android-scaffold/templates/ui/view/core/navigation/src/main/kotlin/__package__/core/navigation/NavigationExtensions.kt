package {{package}}.core.navigation

import android.net.Uri
import androidx.fragment.app.Fragment
import androidx.navigation.NavDeepLinkRequest
import androidx.navigation.fragment.findNavController

/** 他の feature の画面へ遷移する（遷移先の Fragment クラスを知らずに済む）。 */
fun Fragment.navigateToDeepLink(uri: Uri) {
    findNavController().navigate(NavDeepLinkRequest.Builder.fromUri(uri).build())
}
