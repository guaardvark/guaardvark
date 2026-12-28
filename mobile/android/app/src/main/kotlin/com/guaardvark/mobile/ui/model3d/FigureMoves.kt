package com.guaardvark.mobile.ui.model3d

import com.google.android.filament.Box
import com.google.android.filament.Engine
import com.google.android.filament.gltfio.FilamentAsset

/**
 * The moves a figure carries in its own file: which one it is doing, and how one turns into the
 * next. The file must be fully read first. Each move repeats until another is asked for.
 */
class FigureMoves private constructor(private val engine: Engine, asset: FilamentAsset) {
    private val animator = asset.instance.animator
    private val index = (0 until animator.animationCount).associateBy { animator.getAnimationName(it) }
    /** How every part stood before any move, for standing still again. */
    private val parts = asset.entities.filter { engine.transformManager.hasComponent(it) }
    private val still = parts.map { e -> engine.transformManager.let { it.getTransform(it.getInstance(e), FloatArray(16)) } }
    /** Heights per second the Walk covers, read from how far a foot swings in it. */
    val walkSpeed: Float

    private var now = STILL
    private var at = 0f
    private var before = STILL
    private var beforeAt = 0f
    private var fade = 0f
    private var faded = 0f

    init {
        val rm = engine.renderableManager
        // The boxes in the file are of the figure standing; a leap or a reach leaves them.
        asset.renderableEntities.forEach { e ->
            val r = rm.getInstance(e)
            val b = rm.getAxisAlignedBoundingBox(r, null)
            rm.setAxisAlignedBoundingBox(r, Box(b.center[0], b.center[1], b.center[2], b.halfExtent[0] + REACH, b.halfExtent[1] + REACH, b.halfExtent[2] + REACH))
        }
        walkSpeed = index["Walk"]?.let { walk -> swing(asset, walk) * 2f / animator.getAnimationDuration(walk) }?.takeIf { it > 0.1f } ?: DoorwayTake.USUAL_SPEED
        stand()
    }

    private fun swing(asset: FilamentAsset, walk: Int): Float {
        val foot = asset.getFirstEntityByName("LeftFoot").takeIf { it != 0 } ?: return 0f
        val tm = engine.transformManager
        val z = List(SAMPLES) { n ->
            animator.applyAnimation(walk, animator.getAnimationDuration(walk) * n / SAMPLES)
            tm.getWorldTransform(tm.getInstance(foot), FloatArray(16))[14]
        }
        return z.max() - z.min()
    }

    /** Goes over to [name] in [seconds]; null stands still. A name this file does not have changes nothing. */
    fun play(name: String?, seconds: Float = FADE) {
        val next = if (name == null) STILL else index[name] ?: return
        if (next == now) return
        before = now; beforeAt = at; faded = 0f
        fade = if (before == STILL || next == STILL) 0f else seconds
        now = next; at = 0f
        if (now == STILL) stand()
    }

    /** Moves on by [seconds]; false when the figure stands still. */
    fun step(seconds: Float): Boolean {
        if (now == STILL) return false
        at = (at + seconds) % animator.getAnimationDuration(now).coerceAtLeast(0.01f)
        animator.applyAnimation(now, at)
        if (faded < fade) {
            faded += seconds
            beforeAt = (beforeAt + seconds) % animator.getAnimationDuration(before).coerceAtLeast(0.01f)
            val k = (faded / fade).coerceIn(0f, 1f)
            animator.applyCrossFade(before, beforeAt, k * k * (3f - 2f * k))
        }
        animator.updateBoneMatrices()
        return true
    }

    private fun stand() {
        val tm = engine.transformManager
        parts.forEachIndexed { n, e -> tm.setTransform(tm.getInstance(e), still[n]) }
        animator.updateBoneMatrices()
    }

    companion object {
        private const val STILL = -1
        private const val FADE = 0.25f
        private const val SAMPLES = 16
        /** Body heights a hand or a foot can get outside the standing figure's box. */
        private const val REACH = 0.6f

        /** Null when the file has no moves. */
        fun of(engine: Engine, asset: FilamentAsset): FigureMoves? =
            if (asset.instance.animator.animationCount > 0) FigureMoves(engine, asset) else null
    }
}
