package com.twidi.twicc.share

import org.junit.Assert.*
import org.junit.Test

class EndedShareIdsTest {
    @Test fun `keeps the last 20`() {
        val ids = EndedShareIds()
        (1..25).forEach { ids.add("id-$it") }
        assertEquals((6..25).map { "id-$it" }, ids.toList())
        assertFalse("id-5" in ids)
        assertTrue("id-6" in ids)
        assertTrue("id-25" in ids)
    }

    @Test fun `re-adding moves to newest`() {
        val ids = EndedShareIds(capacity = 3)
        listOf("a", "b", "c").forEach(ids::add)
        ids.add("a")
        assertEquals(listOf("b", "c", "a"), ids.toList())
        ids.add("d")
        assertEquals(listOf("c", "a", "d"), ids.toList())
        assertFalse("b" in ids)
    }

    @Test fun `round trips through toList`() {
        val ids = EndedShareIds()
        listOf("x", "y", "z").forEach(ids::add)
        val restored = EndedShareIds(initial = ids.toList())
        assertEquals(ids.toList(), restored.toList())
        assertTrue("y" in restored)
        val trimmed = EndedShareIds(capacity = 2, initial = listOf("x", "y", "x", "z"))
        assertEquals(listOf("x", "z"), trimmed.toList())
    }
}
