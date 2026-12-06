package com.example.legacy

import androidx.test.InstrumentationRegistry // expect: instrumentation-registry-legacy
import androidx.test.rule.ActivityTestRule // expect: activity-test-rule
import androidx.test.runner.AndroidJUnit4 // expect: android-junit4-legacy
import kotlinx.coroutines.experimental.launch // expect: kotlin-coroutines-experimental
import kotlinx.coroutines.test.runBlockingTest // expect: coroutines-test-legacy
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class LegacyTest {
    @get:Rule
    val rule = ActivityTestRule(MainActivity::class.java) // expect: activity-test-rule

    @Test
    fun test() = runBlockingTest { // expect: coroutines-test-legacy
    }
}
