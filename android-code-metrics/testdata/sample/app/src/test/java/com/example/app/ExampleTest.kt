package com.example.app

class ExampleTest { // expect-class: ExampleTest functions=1
    @Test
    fun `adds numbers when both are positive`() { // expect: adds numbers when both are positive class=ExampleTest cc=1 lines=3
        assertEquals(4, 2 + 2)
    }
}
