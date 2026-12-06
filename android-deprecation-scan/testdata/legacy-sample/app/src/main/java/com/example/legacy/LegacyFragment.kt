@file:Suppress("DEPRECATION", "UNCHECKED_CAST") // expect: suppressed-deprecation

package com.example.legacy

import android.app.Activity
import android.app.Application
import android.os.Bundle
import android.view.View
import androidx.fragment.app.Fragment
import androidx.fragment.app.FragmentPagerAdapter // expect: fragment-pager-adapter
import com.google.android.material.bottomnavigation.BottomNavigationView
import com.google.android.material.navigation.NavigationView

class LegacyFragment : Fragment() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        retainInstance = true // expect: fragment-retain-instance
        setHasOptionsMenu(true) // expect: fragment-options-menu
    }

    override fun onActivityCreated(savedInstanceState: Bundle?) { // expect: fragment-on-activity-created
        super.onActivityCreated(savedInstanceState)
    }

    fun openDialog(other: Fragment) {
        other.setTargetFragment(this, 1) // expect: fragment-target-fragment
        val color = resources.getColor(R.color.primary, null)
        val nav: BottomNavigationView = requireView().findViewById(R.id.nav) // expect: find-view-by-id
        nav.setOnNavigationItemSelectedListener { true } // expect: bottom-nav-listener
        val drawer: NavigationView = requireView().findViewById(R.id.drawer) // expect: find-view-by-id
        drawer.setNavigationItemSelectedListener { true }
        val bundle = requireArguments()
        val item = bundle.getParcelable<User>("item") // expect: parcelable-extra
        val item2 = BundleCompat.getParcelable(bundle, "item", User::class.java)
    }
}

// ActivityLifecycleCallbacks の onActivityCreated は非推奨ではない
class Callbacks : Application.ActivityLifecycleCallbacks {
    override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) {}
    override fun onActivityStarted(activity: Activity) {}
}
