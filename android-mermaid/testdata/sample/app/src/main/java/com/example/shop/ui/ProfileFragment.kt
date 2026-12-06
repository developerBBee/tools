package com.example.shop.ui

import android.os.Bundle
import androidx.fragment.app.Fragment

class ProfileFragment : Fragment() {
    fun onLogout() {
        ConfirmDialog().show(childFragmentManager, "confirm")
    }

    companion object {
        fun newInstance(user: String): ProfileFragment {
            val f = ProfileFragment()
            f.arguments = Bundle().apply { putString("user", user) }
            return f
        }
    }
}
