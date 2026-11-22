package com.twidi.twicc.share

import org.junit.Assert.*
import org.junit.Test

class ShareSessionTest {
    private fun share(id: String, hasTextFile: Boolean = false) = PendingShare(
        id = id,
        uris = listOf("content://docs/$id"),
        files = listOf(ShareFile("$id.pdf", 42L)),
        text = if (hasTextFile) "" else "hello",
        hasTextFile = hasTextFile,
    )

    private fun session(vararg ended: String) = ShareSession<String>(EndedShareIds(initial = ended.toList()))

    @Test fun `receive replaces and reports the old share`() {
        val session = session()
        val first = share("a")
        val second = share("b")
        assertNull(session.receive(first))
        assertEquals(first, session.pending)

        val replaced = session.receive(second)
        assertEquals(EndedShare(first, ShareEnd.REPLACED, deleteTextFileNow = false), replaced)
        assertEquals(second, session.pending)
        assertTrue("a" in session.endedIds)
        assertFalse("b" in session.endedIds)
    }

    @Test fun `receive ignores an ended id`() {
        val session = session("a")
        assertNull(session.receive(share("a")))
        assertNull(session.pending)

        val current = share("b")
        session.receive(current)
        assertNull(session.receive(share("a")))
        assertEquals(current, session.pending)
        assertEquals(listOf("a"), session.endedIds.toList())
    }

    @Test fun `receive of the pending id is ignored`() {
        val session = session()
        val first = share("a")
        session.receive(first)
        assertNull(session.receive(first.copy(text = "other")))
        assertSame(first, session.pending)
        assertFalse("a" in session.endedIds)
    }

    @Test fun `end records the id`() {
        ShareEnd.entries.forEach { reason ->
            val session = session()
            val pending = share("a")
            session.receive(pending)
            assertEquals(EndedShare(pending, reason, deleteTextFileNow = false), session.end("a", reason))
            assertNull(session.pending)
            assertTrue("a" in session.endedIds)
            assertNull(session.receive(share("a")))
        }
    }

    @Test fun `end of an unknown id is null`() {
        val session = session()
        assertNull(session.end("a", ShareEnd.COMPLETED))
        val pending = share("b")
        session.receive(pending)
        assertNull(session.end("a", ShareEnd.CANCELLED))
        assertEquals(pending, session.pending)
        assertTrue(session.endedIds.toList().isEmpty())
    }

    @Test fun `record adds an id that was never pending`() {
        val session = session()
        val pending = share("b")
        session.receive(pending)
        session.record("a")
        assertTrue("a" in session.endedIds)
        assertEquals(pending, session.pending)
        assertNull(session.receive(share("a")))
    }

    @Test fun `record refuses the pending id`() {
        val session = session()
        val pending = share("a")
        session.receive(pending)
        assertThrows(IllegalArgumentException::class.java) { session.record("a") }
        assertEquals(pending, session.pending)
        assertFalse("a" in session.endedIds)
    }

    @Test fun `token lookup marks delivered`() {
        val session = session()
        assertNull(session.urisForToken("a"))
        session.receive(share("a", hasTextFile = true))
        assertNull(session.urisForToken("b"))
        assertEquals(listOf("content://docs/a"), session.urisForToken("a"))
        assertFalse(session.end("a", ShareEnd.COMPLETED)!!.deleteTextFileNow)
    }

    @Test fun `token lookup of another id leaves the pending share undelivered`() {
        val session = session()
        session.receive(share("a", hasTextFile = true))
        assertNull(session.urisForToken("b"))
        assertTrue(session.end("a", ShareEnd.CANCELLED)!!.deleteTextFileNow)
    }

    @Test fun `a new share starts undelivered after a delivered one ends`() {
        val session = session()
        session.receive(share("a", hasTextFile = true))
        session.urisForToken("a")
        assertFalse(session.end("a", ShareEnd.COMPLETED)!!.deleteTextFileNow)

        session.receive(share("b", hasTextFile = true))
        assertTrue(session.end("b", ShareEnd.CANCELLED)!!.deleteTextFileNow)
        assertEquals(listOf("a"), session.onBrowserSessionClosed())
    }

    @Test fun `undelivered text file is deleted at end`() {
        listOf(ShareEnd.CANCELLED, ShareEnd.DROPPED, ShareEnd.INTERRUPTED, ShareEnd.COMPLETED).forEach { reason ->
            val session = session()
            session.receive(share("a", hasTextFile = true))
            assertTrue(session.end("a", reason)!!.deleteTextFileNow)
            assertEquals(emptyList<String>(), session.onBrowserSessionClosed())
        }
        val session = session()
        session.receive(share("a", hasTextFile = true))
        assertTrue(session.receive(share("b"))!!.deleteTextFileNow)
    }

    @Test fun `delivered text file waits for session close`() {
        val session = session()
        session.receive(share("a", hasTextFile = true))
        session.urisForToken("a")
        val replaced = session.receive(share("b", hasTextFile = true))
        assertEquals(ShareEnd.REPLACED, replaced!!.reason)
        assertFalse(replaced.deleteTextFileNow)

        session.urisForToken("b")
        assertFalse(session.end("b", ShareEnd.COMPLETED)!!.deleteTextFileNow)

        assertEquals(setOf("a", "b"), session.onBrowserSessionClosed().toSet())
        assertEquals(emptyList<String>(), session.onBrowserSessionClosed())
    }

    @Test fun `delivered text file of a pending share survives session close`() {
        val session = session()
        session.receive(share("a", hasTextFile = true))
        session.urisForToken("a")
        assertEquals(emptyList<String>(), session.onBrowserSessionClosed())
        assertEquals("a", session.pending?.id)
    }

    @Test fun `session close makes a pending share undelivered`() {
        val session = session()
        session.receive(share("a", hasTextFile = true))
        session.urisForToken("a")
        assertEquals(emptyList<String>(), session.onBrowserSessionClosed())

        assertTrue(session.end("a", ShareEnd.COMPLETED)!!.deleteTextFileNow)
        assertEquals(emptyList<String>(), session.onBrowserSessionClosed())
    }

    @Test fun `a share delivered again after a session close waits for the next close`() {
        val session = session()
        session.receive(share("a", hasTextFile = true))
        session.urisForToken("a")
        session.onBrowserSessionClosed()
        session.urisForToken("a")

        assertFalse(session.end("a", ShareEnd.COMPLETED)!!.deleteTextFileNow)
        assertEquals(listOf("a"), session.onBrowserSessionClosed())
        assertEquals(emptyList<String>(), session.onBrowserSessionClosed())
    }

    @Test fun `delivered share without a text file is never returned at session close`() {
        val session = session()
        session.receive(share("a"))
        session.urisForToken("a")
        session.end("a", ShareEnd.COMPLETED)
        assertEquals(emptyList<String>(), session.onBrowserSessionClosed())
    }

    @Test fun `heartbeat without support drops the pending share`() {
        val session = session()
        assertNull(session.heartbeat(false))
        val pending = share("a", hasTextFile = true)
        session.receive(pending)
        assertEquals(EndedShare(pending, ShareEnd.DROPPED, deleteTextFileNow = true), session.heartbeat(false))
        assertNull(session.pending)
        assertTrue("a" in session.endedIds)
    }

    @Test fun `heartbeat with support keeps it`() {
        val session = session()
        val pending = share("a")
        session.receive(pending)
        assertNull(session.heartbeat(true))
        assertEquals(pending, session.pending)
        assertFalse("a" in session.endedIds)
    }
}
