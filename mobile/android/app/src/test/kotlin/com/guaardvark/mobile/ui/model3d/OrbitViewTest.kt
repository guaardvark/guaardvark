package com.guaardvark.mobile.ui.model3d

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.tan

class OrbitViewTest {
    private fun figure() = OrbitView().apply { setAspect(1080f / 2340f); setModel(0.3f, 0.5f, 0.3f) }
    private fun OrbitView.run(seconds: Float) { repeat((seconds * 60).toInt()) { step(1f / 60f) } }

    @Test fun theWholeModelFitsOnATallAndAWideScreen() {
        for (aspect in listOf(1080f / 2340f, 2340f / 1080f, 1f)) for (half in listOf(Triple(0.3f, 0.5f, 0.3f), Triple(0.5f, 0.1f, 0.4f))) {
            val v = OrbitView().apply { setAspect(aspect); setModel(half.first, half.second, half.third) }
            val reach = kotlin.math.hypot(half.first, half.third)
            val seenHalfHeight = (v.distance - reach) * tan(Math.toRadians(OrbitView.FOV / 2)).toFloat()
            assertTrue("height at $aspect", seenHalfHeight >= half.second)
            assertTrue("width at $aspect", seenHalfHeight * aspect >= reach)
        }
    }

    @Test fun itArrivesFacingThePersonAndThenStops() {
        val v = figure().apply { arrive() }
        assertTrue(v.yaw < -30f)
        v.run(4f)
        assertEquals(0f, v.yaw, 0.01f)
        val seenHalfWidth = (v.distance - 0.3f) * tan(Math.toRadians(OrbitView.FOV / 2)).toFloat() * 1080f / 2340f
        assertTrue("its front fills the width and fits", seenHalfWidth in 0.3f..0.36f)
        assertFalse("nothing moves, so nothing is drawn", v.step(1f / 60f))
    }

    @Test fun aLongThingIsMetFromTheCornerAndItsFrontComesCloser() {
        val car = OrbitView().apply { setAspect(1080f / 2340f); setModel(0.25f, 0.15f, 0.5f); arrive() }
        car.run(4f)
        assertEquals(-35f, car.yaw, 0.01f)
        car.face(0f)
        car.run(4f)
        assertTrue(car.distance < car.fitDistance * 0.75f)
        car.turn(60f, 0f)
        car.run(4f)
        assertEquals("every side fits again", car.fitDistance, car.distance, 0.01f)
        assertFalse(car.step(1f / 60f))
    }

    @Test fun aSideIsReachedByTheShorterWay() {
        val v = figure()
        v.turn(1000f, 0f)
        val from = v.yaw
        v.face(180f)
        v.run(5f)
        assertTrue(abs(v.yaw - from) <= 180f)
        assertEquals(180f, abs(OrbitView.shortest(v.yaw)), 0.1f)
    }

    @Test fun aFlickSlowsToAStopAndATouchStopsIt() {
        val v = figure()
        v.flick(1500f)
        assertTrue(v.step(1f / 60f))
        v.run(6f)
        assertFalse(v.step(1f / 60f))
        v.flick(1500f); v.hold()
        assertFalse(v.step(1f / 60f))
    }

    @Test fun zoomStaysOutsideTheModelAndWithinReach() {
        val v = figure()
        repeat(60) { v.pinch(1.5f, 0f, 0f) }
        assertTrue(v.distance > 0.5f)
        repeat(60) { v.pinch(0.5f, 1f, 1f) }
        assertEquals(v.fitDistance * 3f, v.distance, 0.01f)
        assertTrue(abs(v.panX) <= 0.43f && abs(v.panY) <= 0.5f)
    }

    @Test fun theTurntableWaitsForAFinger() {
        val v = figure().apply { turntable = true }
        v.run(1f)
        assertEquals(OrbitView.TURNTABLE_PER_S, v.yaw, 0.6f)
        v.held = true
        assertFalse(v.step(1f / 60f))
    }

    @Test fun theModelTurnsAboutItsOwnMiddle() {
        val v = figure().apply { turn(200f, 0f) }
        val m = v.modelMatrix(floatArrayOf(0.2f, 0.4f, -0.1f))
        val at = (0..2).map { m[it] * 0.2f + m[4 + it] * 0.4f + m[8 + it] * -0.1f + m[12 + it] }
        at.forEach { assertEquals(0f, it, 1e-5f) }
    }

    @Test fun buttonsLeaveTheWholeFigureInSight() {
        val v = figure().apply { arrive(); run(3f) }
        fun place(): Pair<Float, Float> {
            val half = 0.5f / ((v.distance - 0.3f) * tan(Math.toRadians(OrbitView.FOV / 2)).toFloat()) / 2f
            return (0.5f + v.lift - half) to (0.5f + v.lift + half)
        }
        v.cover(0.1f, 0.35f)
        v.run(4f)
        val (feet, head) = place()
        assertTrue("feet at $feet", feet >= 0.35f)
        assertTrue("head at $head", head <= 0.9f)
        assertFalse(v.step(1f / 60f))
        val near = v.distance
        v.cover(0f, 0f)
        v.run(4f)
        assertEquals(0f, v.lift, 0f)
        assertTrue("it fills the cleared screen again", v.distance <= near)
        v.cover(0.2f, 0.8f)
        v.run(4f)
        assertTrue("a low screen keeps a figure of some size", v.distance < near * 1.5f)
    }

    @Test fun aViewSetByHandKeepsItsZoom() {
        val v = figure().apply { arrive(); run(3f) }
        v.pinch(1.8f, 0f, 0f)
        val own = v.distance
        v.cover(0.1f, 0.35f)
        v.run(3f)
        assertEquals(own, v.distance, 0f)
    }
}
