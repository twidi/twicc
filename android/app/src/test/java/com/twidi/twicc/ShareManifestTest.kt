package com.twidi.twicc

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.w3c.dom.Element

class ShareManifestTest {
    private val android = "http://schemas.android.com/apk/res/android"
    private val manifest = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }
        .newDocumentBuilder().parse(File("src/main/AndroidManifest.xml"))

    private fun component(tag: String, name: String): Element {
        val nodes = manifest.getElementsByTagName(tag)
        return (0 until nodes.length).map { nodes.item(it) as Element }.single { it.getAttributeNS(android, "name") == name }
    }

    private fun children(parent: Element, tag: String): List<Element> {
        val nodes = parent.getElementsByTagName(tag)
        return (0 until nodes.length).map { nodes.item(it) as Element }
    }

    private fun Element.attribute(name: String): String? = if (hasAttributeNS(android, name)) getAttributeNS(android, name) else null

    @Test fun `share activity is exported with send filters`() {
        val activity = component("activity", ".share.ShareActivity")
        assertEquals("true", activity.attribute("exported"))
        val filters = children(activity, "intent-filter").map { filter ->
            Triple(
                children(filter, "action").map { it.attribute("name") },
                children(filter, "category").map { it.attribute("name") },
                children(filter, "data").map { it.attribute("mimeType") },
            )
        }
        val category = listOf("android.intent.category.DEFAULT")
        assertEquals(
            setOf(
                Triple(listOf("android.intent.action.SEND"), category, listOf("*/*")),
                Triple(listOf("android.intent.action.SEND_MULTIPLE"), category, listOf("*/*")),
            ),
            filters.toSet(),
        )
        assertEquals(2, filters.size)
    }

    @Test fun `share activity has its own task and no history`() {
        val activity = component("activity", ".share.ShareActivity")
        // An absent attribute also reads as "", so check presence: an empty affinity is a real value.
        assertEquals("", activity.attribute("taskAffinity"))
        assertEquals("true", activity.attribute("excludeFromRecents"))
        assertEquals("true", activity.attribute("noHistory"))
        assertEquals("@style/TwiccShare", activity.attribute("theme"))
    }

    @Test fun `shared text provider is private and grants`() {
        val provider = component("provider", ".share.SharedTextProvider")
        assertEquals("\${applicationId}.shared-text", provider.attribute("authorities"))
        assertEquals("false", provider.attribute("exported"))
        assertEquals("true", provider.attribute("grantUriPermissions"))
    }

    @Test fun `share theme derives from the sheet theme in both modes`() {
        for (directory in listOf("values", "values-night")) {
            val styles = DocumentBuilderFactory.newInstance().newDocumentBuilder()
                .parse(File("src/main/res/$directory/styles.xml")).getElementsByTagName("style")
            val share = (0 until styles.length).map { styles.item(it) as Element }.single { it.getAttribute("name") == "TwiccShare" }
            assertTrue(directory, share.getAttribute("parent") == "TwiccSheet")
        }
    }
}
