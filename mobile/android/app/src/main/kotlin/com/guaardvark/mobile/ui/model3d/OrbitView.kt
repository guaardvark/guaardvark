package com.guaardvark.mobile.ui.model3d

import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.sin
import kotlin.math.tan

/**
 * Where the viewer looks from. The model turns ([yaw]) and the camera only rises and falls
 * ([pitch]), so the lights stay beside the person and every side they turn to is lit.
 * Angles are degrees, lengths are the model's own units; no Android or renderer types, so the
 * arithmetic runs in a plain test.
 */
class OrbitView {
    var yaw = 0f; private set
    var pitch = HOME_PITCH; private set
    var distance = 3f; private set
    /** The point looked at, moved sideways and up from the model's middle by two fingers. */
    var panX = 0f; private set
    var panY = 0f; private set

    private var halfX = 0.5f
    private var halfZ = 0.5f
    private var halfWidth = 0.5f
    private var halfHeight = 0.5f
    private var aspect = 1f
    /** Shares of the view's height that buttons cover at the top and the bottom; the model is fitted between them. */
    private var above = 0f
    private var below = 0f
    /** How far up the picture sits now, as a share of the view's height. */
    var lift = 0f; private set
    /** Degrees a second left from a flick. */
    private var spin = 0f
    private var goal: Goal? = null
    private var touched = false
    /** Turning from a close side: ease back until every side fits. */
    private var widen = false
    var turntable = false
    /** A finger is down: the turntable waits. */
    var held = false

    private data class Goal(val yaw: Float, val pitch: Float, val distance: Float, val panX: Float, val panY: Float)

    /** The distance that fits the whole model, whichever side faces the person. */
    val fitDistance: Float get() = fit(halfWidth, halfWidth)

    /** The distance that fits the side seen at [yaw]: closer than [fitDistance] for the front of a long thing. */
    private fun fitAt(yaw: Float): Float {
        val a = Math.toRadians(yaw.toDouble())
        val c = abs(cos(a)).toFloat(); val s = abs(sin(a)).toFloat()
        return fit(halfX * c + halfZ * s, halfX * s + halfZ * c).coerceAtMost(fitDistance)
    }

    private fun fit(across: Float, deep: Float): Float {
        val t = tan(Math.toRadians(FOV / 2.0)).toFloat()
        val free = 1f - above - below
        return max(max(halfHeight * MARGIN_V, halfHeight * MARGIN_CLEAR / free) / t, across * MARGIN_H / (t * aspect)) + deep
    }

    /** Buttons now cover [top] and [bottom] of the view's height. Where they leave too little, as on a phone held sideways, they lie over the model. */
    fun cover(top: Float, bottom: Float) {
        val scale = ((1f - LEAST_FREE) / max(top + bottom, 0.001f)).coerceAtMost(1f)
        if (above == top * scale && below == bottom * scale) return
        above = top * scale; below = bottom * scale
        if (touched) return
        goal = (goal ?: Goal(yaw, pitch, distance, panX, panY)).let { it.copy(distance = if (turntable || widen) fitDistance else fitAt(it.yaw)) }
    }

    /** A car or a boat says little head-on, so its first look is from the corner; a figure faces the person. */
    private val homeYaw: Float get() = if (halfZ > halfX * LONG) CORNER_YAW else 0f

    /** A model's half sizes: across is its widest reach while turning, not its front's width. */
    fun setModel(halfX: Float, halfY: Float, halfZ: Float) {
        this.halfX = halfX; this.halfZ = halfZ
        halfWidth = max(hypot(halfX, halfZ), 0.001f)
        halfHeight = max(halfY, 0.001f)
        touched = false
        settle()
    }

    fun setAspect(a: Float) {
        if (a <= 0f || a == aspect) return
        aspect = a
        if (!touched) settle()
    }

    private fun settle() {
        distance = fitDistance
        panX = 0f; panY = 0f; pitch = HOME_PITCH
    }

    /** The first look: the model turns to face the person as it arrives. */
    fun arrive() {
        yaw = homeYaw + ARRIVE_YAW
        distance = fitDistance * ARRIVE_BACK
        goal = Goal(homeYaw, HOME_PITCH, fitAt(homeYaw), 0f, 0f)
    }

    fun hold() { spin = 0f; goal = null }

    fun turn(dxDp: Float, dyDp: Float) {
        hold()
        yaw += dxDp * TURN_PER_DP
        widen = !touched
        pitch = (pitch + dyDp * TURN_PER_DP).coerceIn(-MAX_PITCH, MAX_PITCH)
    }

    fun flick(dpPerSecond: Float) { spin = (dpPerSecond * TURN_PER_DP).coerceIn(-MAX_SPIN, MAX_SPIN) }

    /** Two fingers: [scale] over 1 comes closer; the drag is a share of the view's height. */
    fun pinch(scale: Float, dxShare: Float, dyShare: Float) {
        hold()
        touched = true
        val radius = max(halfWidth, halfHeight)
        if (scale > 0f) distance = (distance / scale).coerceIn(halfWidth + radius * NEAREST, fitDistance * FARTHEST)
        val seen = 2f * distance * tan(Math.toRadians(FOV / 2.0)).toFloat()
        panX = (panX - dxShare * seen).coerceIn(-halfWidth, halfWidth)
        panY = (panY + dyShare * seen).coerceIn(-halfHeight, halfHeight)
    }

    /** Front, side and back, by the shorter way round and at the full-model distance. */
    fun face(degrees: Float) {
        turntable = false
        spin = 0f
        touched = false
        widen = false
        goal = Goal(yaw + shortest(degrees - yaw), HOME_PITCH, fitAt(degrees), 0f, 0f)
    }

    /** Moves on by [seconds]; true while something still moves. */
    fun step(seconds: Float): Boolean {
        val s = seconds.coerceIn(0f, 0.1f)
        val lifting = rise(s)
        return swing(s) || lifting
    }

    private fun rise(s: Float): Boolean {
        val to = (below - above) / 2f
        if (lift == to) return false
        lift += (to - lift) * (1f - exp(-s * EASE))
        if (abs(to - lift) < 0.0005f) lift = to
        return true
    }

    private fun swing(s: Float): Boolean {
        goal?.let { g ->
            val k = 1f - exp(-s * EASE)
            yaw += (g.yaw - yaw) * k
            pitch += (g.pitch - pitch) * k
            distance += (g.distance - distance) * k
            panX += (g.panX - panX) * k
            panY += (g.panY - panY) * k
            if (abs(g.yaw - yaw) < 0.05f && abs(g.pitch - pitch) < 0.05f && abs(g.distance - distance) < fitDistance * 0.0005f) {
                yaw = g.yaw; pitch = g.pitch; distance = g.distance; panX = g.panX; panY = g.panY
                goal = null
            }
            return true
        }
        val still = !ease(s)
        if (spin != 0f) {
            yaw += spin * s
            spin *= exp(-s * FRICTION)
            if (abs(spin) < 2f) spin = 0f
            return true
        }
        if (turntable && !held) {
            yaw += TURNTABLE_PER_S * s
            widen = !touched
            return true
        }
        return !still
    }

    private fun ease(s: Float): Boolean {
        if (!widen || touched) return false
        val left = fitDistance - distance
        if (left <= fitDistance * 0.0005f) { widen = false; return false }
        distance += left * (1f - exp(-s * EASE))
        return true
    }

    /** The camera's place for the renderer: x, y, z, before the pan is added. */
    fun eye(): FloatArray {
        val p = Math.toRadians(pitch.toDouble())
        return floatArrayOf(0f, (sin(p) * distance).toFloat(), (cos(p) * distance).toFloat())
    }

    /** Column-major: the model's middle [center] brought to the origin, then turned by [yaw]. */
    fun modelMatrix(center: FloatArray): FloatArray {
        val a = Math.toRadians(yaw.toDouble())
        val c = cos(a).toFloat(); val s = sin(a).toFloat()
        val x = -center[0]; val y = -center[1]; val z = -center[2]
        return floatArrayOf(
            c, 0f, -s, 0f,
            0f, 1f, 0f, 0f,
            s, 0f, c, 0f,
            c * x + s * z, y, -s * x + c * z, 1f,
        )
    }

    companion object {
        /** Vertical field of view: a long lens, so a figure keeps its proportions. */
        const val FOV = 28.0
        const val HOME_PITCH = 6f
        private const val MAX_PITCH = 85f
        private const val MARGIN_V = 1.28f
        private const val MARGIN_H = 1.06f
        /** Around the model where buttons already mark the edge. */
        private const val MARGIN_CLEAR = 1.1f
        private const val LEAST_FREE = 0.5f
        private const val TURN_PER_DP = 0.45f
        private const val MAX_SPIN = 900f
        private const val FRICTION = 2.6f
        private const val EASE = 5f
        private const val NEAREST = 0.35f
        private const val FARTHEST = 3f
        /** Deeper than wide by this much is a long thing. */
        const val LONG = 1.5f
        const val CORNER_YAW = -35f
        private const val ARRIVE_YAW = -75f
        private const val ARRIVE_BACK = 1.25f
        /** GlbViewer.jsx TURNTABLE_DEG_PER_S. */
        const val TURNTABLE_PER_S = 30f

        /** [d] degrees as the same turn between -180 and 180. */
        fun shortest(d: Float): Float {
            val r = ((d % 360f) + 540f) % 360f - 180f
            return if (r == -180f) 180f else r
        }
    }
}
