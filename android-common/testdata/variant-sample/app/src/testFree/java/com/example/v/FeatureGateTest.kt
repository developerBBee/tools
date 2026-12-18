package com.example.v

import org.junit.Test
import org.mockito.Mockito

class FeatureGateTest {
    @Test
    fun legacy() {
        FeatureGate().legacy()
        Mockito.mock(Ads::class.java)
        R.string.free_test_fixture
    }
}
