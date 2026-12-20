package com.example.vis

import androidx.appcompat.app.AppCompatActivity
import androidx.fragment.app.Fragment

// AndroidManifest.xml から参照される
class MainActivity : AppCompatActivity() { // expect-internal: internal
    fun open() = HelperFragment() // expect: unused
}

// このファイルの中だけで使う Fragment（フレームワークが作るので private にはしない）
class HelperFragment : Fragment() // expect: review
