/* ホーム画面 */
package com.example.app.ui.home

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import com.example.app.R
import com.example.app.databinding.FragmentHomeBinding

class HomeFragment : BaseFragment<FragmentHomeBinding>() {
    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, s: Bundle?): View {
        val b = FragmentHomeBinding.inflate(inflater, container, false)
        b.list.adapter = UserAdapter(emptyList())
        return b.root
    }

    private fun openDetail() {
        // 詳細画面へ（クラスの中なので拾わない）
        parentFragmentManager.beginTransaction()
            .replace(R.id.container, DetailFragment())
            .commit()
        ConfirmDialogFragment().show(parentFragmentManager, "confirm")
    }

    companion object {
        fun newInstance(): HomeFragment = HomeFragment()
    }
}

fun HomeFragment.log() {
    // 設定画面（トップレベル関数の中なので拾わない）
}
