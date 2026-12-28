package com.guaardvark.mobile.ui.model3d

import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.sin

/**
 * The end of a wall at a doorway, in meters, +Y up. [edge] is on the floor where the wall stops;
 * [along] runs level along the wall toward the opening and [out] level out of the wall into the
 * room, both of length 1; [wall] is how far back along the wall a walk may begin.
 */
class Doorway(val edge: FloatArray, val along: FloatArray, val out: FloatArray, val wall: Float) {
    /** The opening is on the left of someone with their back to this wall. */
    val opensLeft: Boolean get() = along[0] * out[2] - along[2] * out[0] > 0f

    /** Follows the phone's corrections of where the room is. */
    fun moved(dx: Float, dy: Float, dz: Float) = Doorway(floatArrayOf(edge[0] + dx, edge[1] + dy, edge[2] + dz), along, out, wall)

    companion object {
        /** Closer than this, two taps do not say which way a wall runs. */
        private const val APART = 0.35f
        /** A tap this near a wall's surface is on that wall. */
        private const val ON_WALL = 0.2f
        /** The wall must go on this many times farther on one side of the tap than on the other. */
        private const val ONE_SIDED = 3f
        private const val ENOUGH_WALL = 0.6f

        /** From two taps on the floor: where the wall ends, and any spot farther back along it. Null when they are too close. */
        fun fromTaps(edge: FloatArray, back: FloatArray, eye: FloatArray): Doorway? {
            val dx = edge[0] - back[0]; val dz = edge[2] - back[2]
            val far = hypot(dx, dz)
            if (far < APART) return null
            val along = floatArrayOf(dx / far, 0f, dz / far)
            // The person is in the room, so the room's side of the wall is theirs.
            var out = floatArrayOf(-along[2], 0f, along[0])
            if ((eye[0] - edge[0]) * out[0] + (eye[2] - edge[2]) * out[2] < 0f) out = floatArrayOf(along[2], 0f, -along[0])
            return Doorway(edge.copyOf(), along, out, far)
        }

        /** From one tap, when the phone has seen the wall itself and it clearly goes on to one side only. */
        fun fromWalls(tap: FloatArray, eye: FloatArray, walls: List<SeenWall>): Doorway? = walls.mapNotNull { w ->
            val flat = hypot(w.normal[0], w.normal[2])
            if (flat < 0.9f) return@mapNotNull null
            var out = floatArrayOf(w.normal[0] / flat, 0f, w.normal[2] / flat)
            if ((eye[0] - tap[0]) * out[0] + (eye[2] - tap[2]) * out[2] < 0f) out = floatArrayOf(-out[0], 0f, -out[2])
            val off = (tap[0] - w.center[0]) * out[0] + (tap[2] - w.center[2]) * out[2]
            if (abs(off) > ON_WALL || w.outline.isEmpty()) return@mapNotNull null
            val side = floatArrayOf(out[2], 0f, -out[0])
            val reach = w.outline.map { (it[0] - tap[0]) * side[0] + (it[2] - tap[2]) * side[2] }
            val more = reach.max().coerceAtLeast(0f); val less = (-reach.min()).coerceAtLeast(0f)
            val length = maxOf(more, less)
            if (length < ENOUGH_WALL || length < ONE_SIDED * minOf(more, less)) return@mapNotNull null
            val along = if (more > less) floatArrayOf(-side[0], 0f, -side[2]) else side
            abs(off) to Doorway(floatArrayOf(tap[0] - off * out[0], tap[1], tap[2] - off * out[2]), along, out, length)
        }.minByOrNull { it.first }?.second
    }
}

/** A wall as the phone found it: a point on it, the way it faces, and its outline so far. */
class SeenWall(val center: FloatArray, val normal: FloatArray, val outline: List<FloatArray>)

/** Where the figure is at one moment of a take: its place on the floor, the way it faces in degrees, and its move. */
data class Stand(val x: Float, val z: Float, val yaw: Float, val move: String, val fade: Float)

/**
 * The doorway scene: along the wall at a walk, back against it beside the opening, a look round the
 * edge, then out with the pistol up. Lengths inside are in body heights, so a figure of any size
 * plays it. [speed] is how many heights per second its Walk covers and [back] how far its back is
 * from its middle.
 */
class DoorwayTake(val doorway: Doorway, private val speed: Float, private val back: Float) {
    /** Seconds the walk takes at [height] meters: as much wall as there is, within what is good to watch. */
    private fun walk(height: Float) = ((doorway.wall / height - ARRIVE) / speed).coerceIn(SHORT_WALK, LONG_WALK)

    /** The same take after the phone corrected where the room is. */
    fun moved(dx: Float, dy: Float, dz: Float) = DoorwayTake(doorway.moved(dx, dy, dz), speed, back)

    fun length(height: Float): Float = walk(height) + OUT + SWING

    fun at(seconds: Float, height: Float): Stand {
        val walk = walk(height)
        val t = seconds - walk
        // s runs along the wall toward the opening with 0 at its edge, o out of the wall; turn is 0 facing out, 90 along the wall.
        val s: Float; val o: Float; val turn: Float
        val near = back + TOUCH; val clear = back + CLEAR
        when {
            t < 0f -> { s = -ARRIVE + speed * t; o = clear; turn = 90f }
            t < OUT -> { val k = ease(t / TURN); s = -ARRIVE + (ARRIVE - BESIDE) * k; o = clear + (near - clear) * k; turn = 90f * (1f - k) }
            else -> { val k = ease((t - OUT) / SWING); s = -BESIDE + (BESIDE + INTO) * k; o = near + (clear - near) * k; turn = SWUNG * k }
        }
        val a = Math.toRadians(turn.toDouble()); val c = cos(a).toFloat(); val n = sin(a).toFloat()
        val d = doorway
        val fx = c * d.out[0] + n * d.along[0]; val fz = c * d.out[2] + n * d.along[2]
        val (move, fade) = when {
            t < 0f -> "Walk" to 0.25f
            t < LOOK -> "Cover" to 0.6f
            t < BACK -> (if (d.opensLeft) "CoverLeft" else "CoverRight") to 0.35f
            t < OUT -> "Cover" to 0.28f
            else -> "Aim" to 0.55f
        }
        return Stand(
            d.edge[0] + (d.along[0] * s + d.out[0] * o) * height, d.edge[2] + (d.along[2] * s + d.out[2] * o) * height,
            Math.toDegrees(atan2(fx, fz).toDouble()).toFloat(), move, fade,
        )
    }

    private fun ease(k: Float): Float { val v = k.coerceIn(0f, 1f); return v * v * (3f - 2f * v) }

    companion object {
        /** The moves the scene is made of. */
        val NEEDS = setOf("Walk", "Cover", "CoverLeft", "CoverRight", "Aim")
        /** The Walk of a figure whose feet cannot be read, in heights per second. */
        const val USUAL_SPEED = 0.7f
        private const val SHORT_WALK = 0.9f
        private const val LONG_WALK = 4f
        /** Heights from the edge where the walk ends, and where the back rests: a shoulder's width from the opening. */
        private const val ARRIVE = 0.36f
        private const val BESIDE = 0.27f
        private const val INTO = 0.05f
        private const val TOUCH = 0.01f
        private const val CLEAR = 0.17f
        /** Degrees from facing out of the wall to facing through the doorway. */
        private const val SWUNG = 138f
        // Seconds after the walk: turned with the back to the wall, looking, looking back, out.
        private const val TURN = 0.75f
        private const val LOOK = 1.4f
        private const val BACK = 2.7f
        private const val OUT = 3.3f
        private const val SWING = 0.65f
    }
}
