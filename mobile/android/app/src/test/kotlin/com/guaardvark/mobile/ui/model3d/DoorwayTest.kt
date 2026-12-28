package com.guaardvark.mobile.ui.model3d

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.sin

/** A wall along X at z = -2 with the person at the origin, the phone 1.4 m up. */
class DoorwayTest {
    private val eye = floatArrayOf(0f, 0f, 0f)
    private fun floor(x: Float, z: Float = -2f) = floatArrayOf(x, -1.4f, z)
    private fun wall(from: Float, to: Float, z: Float = -2f, normal: FloatArray = floatArrayOf(0f, 0f, 1f)) =
        SeenWall(floatArrayOf((from + to) / 2, 0f, z), normal, listOf(floatArrayOf(from, -1f, z), floatArrayOf(to, -1f, z), floatArrayOf(to, 1f, z), floatArrayOf(from, 1f, z)))

    @Test fun twoTapsSayWhichWayTheWallRunsAndWhereTheRoomIs() {
        val d = Doorway.fromTaps(floor(1f), floor(-1f), eye)!!
        assertArrayEquals(floatArrayOf(1f, 0f, 0f), d.along, 1e-5f)
        assertArrayEquals(floatArrayOf(0f, 0f, 1f), d.out, 1e-5f)
        assertEquals(2f, d.wall, 1e-5f)
        // Back to the wall and facing the person, the figure's left is the person's right.
        assertTrue(d.opensLeft)
        assertFalse(Doorway.fromTaps(floor(-1f), floor(1f), eye)!!.opensLeft)
        assertNull(Doorway.fromTaps(floor(1f), floor(0.8f), eye))
    }

    @Test fun aWallThePhoneHasSeenNeedsOneTap() {
        val d = Doorway.fromWalls(floor(1.1f, -1.9f), eye, listOf(wall(-2f, 1f)))!!
        assertArrayEquals("on the wall itself", floatArrayOf(1.1f, -1.4f, -2f), d.edge, 1e-4f)
        assertArrayEquals(floatArrayOf(1f, 0f, 0f), d.along, 1e-5f)
        assertEquals(3.1f, d.wall, 1e-4f)
        assertArrayEquals(floatArrayOf(-1f, 0f, 0f), Doorway.fromWalls(floor(-2f), eye, listOf(wall(-2f, 1f)))!!.along, 1e-5f)
    }

    @Test fun aWallThatDoesNotSettleItIsLeftToTheSecondTap() {
        assertNull("the tap is in its middle", Doorway.fromWalls(floor(0f), eye, listOf(wall(-1.5f, 1.5f))))
        assertNull("another wall", Doorway.fromWalls(floor(1f, -3f), eye, listOf(wall(-2f, 1f))))
        assertNull("a scrap of wall", Doorway.fromWalls(floor(1f), eye, listOf(wall(0.7f, 1f))))
        assertNull("a floor", Doorway.fromWalls(floor(1f), eye, listOf(wall(-2f, 1f, normal = floatArrayOf(0f, 1f, 0f)))))
        assertNull(Doorway.fromWalls(floor(1f), eye, emptyList()))
    }

    @Test fun theFigureNeverPassesThroughTheWallNorJumps() {
        for (doorway in listOf(Doorway.fromTaps(floor(1f), floor(-1.5f), eye)!!, Doorway.fromTaps(floor(-1f), floor(1.5f), eye)!!)) {
            val take = DoorwayTake(doorway, 0.7f, 0.12f)
            val h = 1.8f
            var last = take.at(0f, h)
            val moves = mutableListOf(last.move)
            var t = 0f
            while (t < take.length(h) + 1f) {
                t += 1f / 60f
                val s = take.at(t, h)
                assertTrue("its back is in the room at $t", s.z - 0.12f * h >= -2f)
                assertTrue("no jump at $t", hypot(s.x - last.x, s.z - last.z) < 0.05f)
                val turned = abs(((s.yaw - last.yaw + 540f) % 360f) - 180f)
                assertTrue("no snap at $t: $turned", turned < 8f)
                if (s.move != last.move) moves += s.move
                last = s
            }
            val look = if (doorway.opensLeft) "CoverLeft" else "CoverRight"
            assertEquals(listOf("Walk", "Cover", look, "Cover", "Aim"), moves)
            // It ends facing into the opening: toward the wall's far side, and past its edge.
            val a = Math.toRadians(last.yaw.toDouble())
            assertTrue(cos(a) < -0.5 && sin(a) * doorway.along[0] > 0.5)
            assertTrue((last.x - doorway.edge[0]) * doorway.along[0] > 0f)
        }
    }

    @Test fun theWalkUsesTheWallThereIs() {
        fun start(wall: Float) = DoorwayTake(Doorway.fromTaps(floor(1f), floor(1f - wall), eye)!!, 0.7f, 0.1f).let { 1f - it.at(0f, 1.8f).x }
        assertEquals(3f, start(3f), 0.02f)
        assertTrue("a long wall is not walked end to end", start(20f) < 6f)
        assertNotNull(start(0.5f))
    }
}
