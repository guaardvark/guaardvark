package com.guaardvark.mobile.ui.model3d

import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.hypot

class RoomPlacementTest {
    private val eye = floatArrayOf(0f, 0f, 0f)
    private val floor = floatArrayOf(0f, -1.4f, -1f)
    private val table = floatArrayOf(0.1f, -0.5f, -0.6f)

    /** One unit high, standing on y = -0.5, with its middle off to one side as some files have it. */
    private fun figure() = RoomPlacement().apply { setModel(floatArrayOf(0.2f, 0f, 0.1f), floatArrayOf(0.2f, 0.5f, 0.1f)) }
    private fun car() = RoomPlacement().apply { setModel(floatArrayOf(0f, 0f, 0f), floatArrayOf(0.2f, 0.15f, 0.5f)) }
    private fun RoomPlacement.at(x: Float, y: Float, z: Float): List<Float> {
        val m = modelMatrix()
        return List(3) { m[it] * x + m[4 + it] * y + m[8 + it] * z + m[12 + it] }
    }

    @Test fun itsFootStandsOnTheSurface() {
        for (p in listOf(figure().apply { place(table, eye); repeat(200) { step(0.016f) } }, figure().apply { place(table, eye); pinch(1.7f, 40f); repeat(200) { step(0.016f) } })) {
            val foot = p.at(0.2f, -0.5f, 0.1f)
            assertEquals(p.x, foot[0], 1e-4f)
            assertEquals(-0.5f, foot[1], 1e-4f)
            assertEquals(p.z, foot[2], 1e-4f)
            assertEquals(p.y + p.height, p.at(0.2f, 0.5f, 0.1f)[1], 1e-3f)
        }
    }

    @Test fun aFigureIsAPersonOnTheFloorAndAFigurineOnATable() {
        assertEquals(1.8f, figure().apply { place(floor, eye) }.height, 1e-3f)
        assertEquals(0.3f, figure().apply { place(table, eye) }.height, 1e-3f)
        assertEquals("a car is measured by its length", 1.5f * 0.3f, car().apply { place(floor, eye) }.height, 1e-3f)
    }

    @Test fun aBigOneIsStoodBackFarEnoughToSee() {
        val p = figure().apply { place(floor, eye) }
        assertTrue(hypot(p.x, p.z) >= p.height)
        val far = figure().apply { place(floatArrayOf(0f, -1.4f, -4f), eye) }
        assertEquals("one already far away stays where it was put", -4f, far.z, 1e-3f)
    }

    @Test fun itsFrontFacesThePersonFromEverySide() {
        for (at in listOf(floatArrayOf(2f, -0.5f, 0f), floatArrayOf(0f, -0.5f, 2f), floatArrayOf(-1.5f, -0.5f, -1.5f))) {
            val p = figure().apply { place(at, eye); repeat(200) { step(0.016f) } }
            val middle = p.at(0.2f, 0f, 0.1f); val front = p.at(0.2f, 0f, 0.2f)
            assertTrue(hypot(front[0], front[2]) < hypot(middle[0], middle[2]) - 0.02f)
        }
    }

    @Test fun fingersResizeWithinReasonAndTurn() {
        val p = figure().apply { place(table, eye) }
        val before = p.yaw
        p.pinch(1f, 30f)
        assertEquals("clockwise fingers turn it clockwise seen from above", before - 30f, p.yaw, 1e-3f)
        repeat(50) { p.pinch(2f, 0f) }
        assertEquals(6f, p.height, 1e-2f)
        repeat(50) { p.pinch(0.5f, 0f) }
        assertEquals(0.05f, p.height, 1e-3f)
        assertNull(p.size())
        p.setSize(RoomPlacement.BIG)
        assertEquals(RoomPlacement.BIG, p.size())
    }

    @Test fun aDragEasesThereAndACorrectionJumps() {
        val p = figure().apply { place(table, eye) }
        val z = p.z
        p.moveTo(floatArrayOf(0f, -0.5f, z - 1f)); p.step(0.016f)
        assertTrue(p.z < z && p.z > z - 1f)
        repeat(200) { p.step(0.016f) }
        assertEquals(z - 1f, p.z, 1e-3f)
        p.shift(0f, 0.02f, 0f)
        assertEquals(-0.48f, p.y, 1e-4f)
    }

    @Test fun sizesReadTheWayPeopleMeasure() {
        assertEquals("30 cm", RoomPlacement.sizeText(0.3f, false))
        assertEquals("5 ft 11 in", RoomPlacement.sizeText(1.8f, true))
        assertEquals("12 in", RoomPlacement.sizeText(0.3f, true))
    }

    /** Filament refuses a material made by another version, and only on the phone, when the room opens. */
    @Test fun theMaterialsWereMadeForTheFilamentInUse() {
        val version = Regex("""(?m)^filament = "1\.(\d+)\.""").find(File("../gradle/libs.versions.toml").readText())!!.groupValues[1].toInt()
        val files = File("src/main/assets/materials").listFiles()!!
        assertEquals(2, files.size)
        for (f in files) {
            val made = ByteBuffer.wrap(f.readBytes(), 12, 4).order(ByteOrder.LITTLE_ENDIAN).int
            assertEquals("${f.name}: run tools/make_materials.sh with matc 1.$version", version, made)
        }
    }
}
