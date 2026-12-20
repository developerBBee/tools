package com.example.vis

import org.junit.Test

class MembersTest {
    @Test
    fun usesTestOnly() {
        check(Members.create().usedByTestOnly == 4)
        check(Members.create().visibleForTesting == 5)
    }

    fun testHelper() = 1 // expect-test: unused
}
