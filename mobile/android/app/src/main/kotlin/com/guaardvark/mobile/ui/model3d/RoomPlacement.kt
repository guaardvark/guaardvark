package com.guaardvark.mobile.ui.model3d

import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.sin

/**
 * Where a model stands in the room and how big it is, in meters, with +Y up. No Android, camera or
 * renderer types, so the arithmetic runs in a plain test.
 */
class RoomPlacement {
    /** The model's own box: the middle of its foot and its half sizes. */
    private var footX = 0f
    private var footY = 0f
    private var footZ = 0f
    private var halfX = 0.5f
    private var halfY = 0.5f
    private var halfZ = 0.5f

    var placed = false; private set
    /** Degrees around the vertical; 0 has the model's front along +Z. */
    var yaw = 0f; private set
    /** Meters per unit of the model's file. */
    var scale = 1f; private set
    var x = 0f; private set
    var y = 0f; private set
    var z = 0f; private set
    private var goalX = 0f
    private var goalY = 0f
    private var goalZ = 0f
    private var goalScale = 1f

    /** The model's height in the room, in meters, once it has finished changing. */
    val height: Float get() = 2f * halfY * goalScale
    /** From its middle to its back, as a share of its height. */
    val back: Float get() = halfZ / (2f * halfY)
    /** The longest side in the room, in meters: what a shadow has to cover. */
    val reach: Float get() = 2f * max(halfY, hypot(halfX, halfZ)) * scale

    /** An upright thing, a figure say, is measured by its height; a car or a sofa by its length. */
    private val upright: Boolean get() = halfY > max(halfX, halfZ)
    private val longest: Float get() = 2f * max(halfY, max(halfX, halfZ))

    fun setModel(center: FloatArray, half: FloatArray) {
        halfX = max(half[0], TINY); halfY = max(half[1], TINY); halfZ = max(half[2], TINY)
        footX = center[0]; footY = center[1] - half[1]; footZ = center[2]
    }

    /**
     * Stands the model at a point on a surface, facing the camera; a car or a boat, which says little
     * head-on, a little turned. A surface well below the camera
     * is a floor and gets the big size; a closer one is a table. A big model is stood back far
     * enough to be seen whole.
     */
    fun place(at: FloatArray, eye: FloatArray) {
        setSize(if (eye[1] - at[1] > FLOOR_BELOW) BIG else SMALL)
        // It grows to its size as it arrives.
        scale = goalScale * ARRIVE
        var dx = at[0] - eye[0]; var dz = at[2] - eye[2]
        val away = hypot(dx, dz)
        if (away < 0.01f) { dx = 0f; dz = -1f } else { dx /= away; dz /= away }
        val distance = max(away, longest * goalScale * ROOM_TO_SEE)
        moveTo(floatArrayOf(eye[0] + dx * distance, at[1], eye[2] + dz * distance))
        x = goalX; y = goalY; z = goalZ
        yaw = Math.toDegrees(atan2(-dx, -dz).toDouble()).toFloat() + if (halfZ > halfX * OrbitView.LONG) OrbitView.CORNER_YAW else 0f
        placed = true
    }

    /** Puts the foot at once where a scene has it, facing [degrees]. */
    fun stand(atX: Float, atY: Float, atZ: Float, degrees: Float) {
        x = atX; y = atY; z = atZ; yaw = degrees
        moveTo(floatArrayOf(x, y, z))
    }

    fun moveTo(at: FloatArray) { goalX = at[0]; goalY = at[1]; goalZ = at[2] }

    /** Follows the phone's corrections of where the surface is, without the ease of a move. */
    fun shift(dx: Float, dy: Float, dz: Float) {
        x += dx; y += dy; z += dz
        goalX += dx; goalY += dy; goalZ += dz
    }

    fun setSize(size: Size) { goalScale = (if (upright) size.tall else size.long) / longest }

    /** Which of the two named sizes it has now, if either. */
    fun size(): Size? = Size.entries.firstOrNull { kotlin.math.abs((if (upright) it.tall else it.long) / longest / goalScale - 1f) < 0.02f }

    /** Two fingers: [zoom] over 1 enlarges; [turned] degrees clockwise on the screen. */
    fun pinch(zoom: Float, turned: Float) {
        if (zoom > 0f) goalScale = (goalScale * zoom).coerceIn(SMALLEST / longest, LARGEST / longest)
        yaw -= turned
    }

    /** Moves on by [seconds] toward where a finger last put it. */
    fun step(seconds: Float) {
        val k = 1f - exp(-seconds.coerceIn(0f, 0.1f) * EASE)
        x += (goalX - x) * k; y += (goalY - y) * k; z += (goalZ - z) * k
        scale += (goalScale - scale) * k
    }

    /** Column-major: the model's foot brought to the origin, sized, turned, then stood in its place. */
    fun modelMatrix(): FloatArray {
        val a = Math.toRadians(yaw.toDouble())
        val c = cos(a).toFloat() * scale; val s = sin(a).toFloat() * scale
        return floatArrayOf(
            c, 0f, -s, 0f,
            0f, scale, 0f, 0f,
            s, 0f, c, 0f,
            x - c * footX - s * footZ, y - scale * footY, z + s * footX - c * footZ, 1f,
        )
    }

    enum class Size(val tall: Float, val long: Float) { SMALL(0.3f, 0.3f), BIG(1.8f, 1.5f) }

    companion object {
        val SMALL = Size.SMALL
        val BIG = Size.BIG
        private const val TINY = 0.0005f
        /** Meters from the phone down to a surface that is taken for the floor: a table is closer, held standing or sitting. */
        private const val FLOOR_BELOW = 0.85f
        /** A phone held upright sees about 1.2 times as high as it is far; this leaves some air over the head. */
        private const val ROOM_TO_SEE = 1.2f
        private const val SMALLEST = 0.05f
        private const val LARGEST = 6f
        private const val EASE = 14f
        private const val ARRIVE = 0.3f

        /** "1.80 m", "30 cm", or "5 ft 11 in" and "12 in" where people measure that way. */
        fun sizeText(meters: Float, feet: Boolean): String {
            if (!feet) return if (meters < 1f) "${Math.round(meters * 100)} cm" else String.format(java.util.Locale.getDefault(), "%.2f m", meters)
            val inches = Math.round(meters / 0.0254f)
            return if (inches < 24) "$inches in" else "${inches / 12} ft ${inches % 12} in"
        }
    }
}
