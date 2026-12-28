package com.guaardvark.mobile.net

import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The 3D page's answers as the backend wrote them (fixtures/studio/SOURCES.md), and what a run sends. */
class ImageTo3dApiTest {
    private inline fun <reified T> read(name: String): T =
        GxJson.decodeFromString<Envelope<T>>(ImageTo3dApiTest::class.java.getResource("/fixtures/studio/$name")!!.readText()).data!!

    @Test fun capabilitiesSayWhatIsMissing() {
        val c = read<ImageTo3dCapsDto>("image3d_capabilities.json")
        assertTrue(c.available && c.installed && c.comfyuiUp)
        assertNull(c.reason)
        assertEquals("trellis2-int8", c.install!!.id)
        assertEquals("DINOv3 License", c.notices.single().name)
        assertEquals(2, c.measured!!.seconds.size)
    }

    @Test fun aSmallPhoneDrawsTheLighterFile() {
        val m = read<Model3dListDto>("image3d_models.json").models.first()
        assertEquals("glb", m.toShow(smallPhone = false))
        assertEquals("glb_vertexcolor", m.toShow(smallPhone = true))
        assertEquals("glb", m.copy(urls = m.urls - "glb_vertexcolor").toShow(smallPhone = true))
        assertTrue(m.sizes.getValue("glb") > m.sizes.getValue("glb_vertexcolor"))
        assertTrue(m.still!!.endsWith("_preview.png"))
    }

    @Test fun aFigureWithMovesIsShownAndSavedWithThem() {
        val m = read<Model3dListDto>("image3d_model_moves.json").models.single()
        assertEquals("glb_moves", m.toShow(smallPhone = false))
        assertEquals("a small phone keeps to the lighter file", "glb_vertexcolor_moves", m.toShow(smallPhone = true))
        assertEquals("${m.stem}_moves.glb", m.savedName)
        assertEquals("Idle", m.moves.first().name)
        assertTrue(m.moves.any { it.name == "CoverLeft" })
        assertTrue(m.sizes.getValue("glb_moves") > m.sizes.getValue("glb"))
        val caps = read<ImageTo3dCapsDto>("image3d_capabilities_moves.json")
        assertEquals("figure-skeleton", caps.moves!!.install!!.id)
        assertNull("an older machine has none to give", read<ImageTo3dCapsDto>("image3d_capabilities.json").moves)
    }

    @Test fun aRunNamesOneSource() {
        assertEquals("/api/outputs/x.png", imageTo3dRequest(uploadUrl = "/api/outputs/x.png")["image"]!!.jsonPrimitive.content)
        val doc = imageTo3dRequest(documentId = 7, seed = 3)
        assertEquals(setOf("document_id", "seed"), doc.keys)
        val cast = imageTo3dRequest(cast = CastSampleRef.parse("4:19"))["cast"]!!.jsonObject
        assertEquals("4", cast["subject_id"]!!.jsonPrimitive.content)
        assertEquals("19", cast["sample_id"]!!.jsonPrimitive.content)
        assertNull(CastSampleRef.parse("4"))
        assertNull(CastSampleRef.parse("a:b"))
        assertNull(CastSampleRef.parse(null))
    }
}
