package com.guaardvark.mobile.ui.model3d

import android.content.Context
import android.opengl.EGL14
import android.opengl.EGLContext
import android.opengl.EGLDisplay
import android.opengl.EGLSurface
import android.opengl.GLES11Ext
import android.opengl.GLES20
import android.opengl.Matrix
import com.google.android.filament.Box
import com.google.android.filament.Camera
import com.google.android.filament.Engine
import com.google.android.filament.EntityManager
import com.google.android.filament.IndexBuffer
import com.google.android.filament.IndirectLight
import com.google.android.filament.LightManager
import com.google.android.filament.Material
import com.google.android.filament.MaterialInstance
import com.google.android.filament.RenderableManager
import com.google.android.filament.Scene
import com.google.android.filament.Texture
import com.google.android.filament.TextureSampler
import com.google.android.filament.VertexBuffer
import com.google.ar.core.Anchor
import com.google.ar.core.Config
import com.google.ar.core.Coordinates2d
import com.google.ar.core.Frame
import com.google.ar.core.LightEstimate
import com.google.ar.core.Plane
import com.google.ar.core.Pose
import com.google.ar.core.Session
import com.google.ar.core.TrackingFailureReason
import com.google.ar.core.TrackingState
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.concurrent.thread
import kotlin.math.max
import kotlin.math.sqrt

/** What the person sees said while a model is put in the room. */
enum class RoomState { LOOKING, TOO_DARK, TOO_FAST, TOO_PLAIN, CAMERA_BUSY, STANDING }

/**
 * The real room around a model: the phone's camera picture, where the phone is, the surfaces it
 * has found and the light in the room, all from ARCore on this phone. [ModelRenderer] draws it.
 * Every call is on the main thread. ARCore writes the camera picture into OpenGL textures, so this
 * holds a small OpenGL context of its own, which the renderer shares. [onLost] is called once when the
 * camera has gone for good and only a new room will bring it back.
 */
class ArRoom(context: Context, private val onState: (RoomState) -> Unit, private val onSize: (Float) -> Unit, private val onLost: () -> Unit) {
    val placement = RoomPlacement()
    /** The model is read and can be shown: until then no place is taken for it. */
    var ready = false
    /** The model has a place and the phone knows where it is itself; without both it is not drawn. */
    var standing = false
        private set
    /** A doorway is being pointed out. The figure is off the floor meanwhile: it would stand in front of the spot to tap. */
    private var pointing = false
    val shows get() = standing && !pointing

    private val egl: EGLDisplay
    val gl: EGLContext
    private val pixel: EGLSurface
    private val session: Session
    private val feeds = IntArray(FEEDS)
    private val app = context.applicationContext

    private var engine: Engine? = null
    private var scene: Scene? = null
    private var light = 0
    private var reflections: Texture? = null
    private var feedTextures: List<Texture> = emptyList()
    private lateinit var feedMaterial: Material
    private lateinit var feedInstance: MaterialInstance
    private lateinit var feedVertices: VertexBuffer
    private lateinit var groundMaterial: Material
    private lateinit var groundInstance: MaterialInstance
    private lateinit var groundVertices: VertexBuffer
    private lateinit var quad: IndexBuffer
    private lateinit var wallVertices: VertexBuffer
    private lateinit var wallInstance: MaterialInstance
    private var wallEntity = 0
    private var walled = false
    private var feedEntity = 0
    private var groundEntity = 0
    private var ambient: IndirectLight? = null

    private var running = false
    /** The person is looking at the room, so a camera that was taken away is asked for again. */
    private var wanted = false
    private var tried = 0L
    private var fresh = 0L
    private var closed = false
    private var width = 0
    private var height = 0
    private var frame: Frame? = null
    private var seen = 0L
    private var drawn = 0L
    private var uvStale = true
    private var anchor: Anchor? = null
    private var stood: FloatArray? = null
    private var surface: Plane? = null
    private var state: RoomState? = null
    private var told = -1f

    /** Heights per second the figure's Walk covers; the renderer reads it from the model. */
    var walkSpeed = DoorwayTake.USUAL_SPEED
    private var take: DoorwayTake? = null
    private var into = 0f
    private var cue: Pair<String, Float>? = null
    private var cued: String? = null

    /** The light in the room, eased so a passing shadow does not flicker: direction, strength, and nine bands of ambient. */
    private val key = floatArrayOf(0.4f, 0.8f, 0.45f)
    private val keyColor = floatArrayOf(0.8f, 0.8f, 0.8f)
    private val bands = FloatArray(27)
    private var lit = false
    private var sinceAmbient = 0

    init {
        egl = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
        val v = IntArray(2)
        check(EGL14.eglInitialize(egl, v, 0, v, 1)) { "no OpenGL" }
        val configs = arrayOfNulls<android.opengl.EGLConfig>(1); val found = IntArray(1)
        EGL14.eglChooseConfig(egl, intArrayOf(EGL14.EGL_RENDERABLE_TYPE, ES3_BIT, EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT, EGL14.EGL_NONE), 0, configs, 0, 1, found, 0)
        check(found[0] > 0) { "no OpenGL ES 3" }
        gl = EGL14.eglCreateContext(egl, configs[0], EGL14.EGL_NO_CONTEXT, intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 3, EGL14.EGL_NONE), 0)
        pixel = EGL14.eglCreatePbufferSurface(egl, configs[0], intArrayOf(EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE), 0)
        current()
        GLES20.glGenTextures(FEEDS, feeds, 0)
        feeds.forEach { GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, it) }
        GLES20.glFlush()
        session = try {
            Session(context).also { s ->
                s.configure(s.config.apply {
                    // Never waits for the camera: the renderer asks again on the next screen refresh.
                    updateMode = Config.UpdateMode.LATEST_CAMERA_IMAGE
                    focusMode = Config.FocusMode.AUTO
                    planeFindingMode = Config.PlaneFindingMode.HORIZONTAL
                    lightEstimationMode = Config.LightEstimationMode.ENVIRONMENTAL_HDR
                    // The parts of ARCore that send anything to Google's servers for a feature stay off.
                    cloudAnchorMode = Config.CloudAnchorMode.DISABLED
                    geospatialMode = Config.GeospatialMode.DISABLED
                })
                s.setCameraTextureNames(feeds)
            }
        } catch (t: Throwable) {
            releaseGl()
            throw t
        }
    }

    private fun current() { EGL14.eglMakeCurrent(egl, pixel, pixel, gl) }

    /** Opens the camera; false when another app holds it. */
    fun resume(): Boolean {
        if (closed || running) return running
        wanted = true
        current()
        running = runCatching { session.resume() }.onFailure { android.util.Log.w(TAG, "camera", it) }.isSuccess
        if (!running) say(RoomState.CAMERA_BUSY)
        return running
    }

    fun pause() {
        wanted = false
        rest()
    }

    private fun rest() {
        if (!running) return
        running = false
        fresh = 0L
        frame = null
        session.pause()
    }

    /** Puts the camera picture and the shadow's floor into the renderer's scene; [sun] and [mirror] stay the renderer's. */
    fun attach(e: Engine, s: Scene, sun: Int, mirror: Texture) {
        engine = e; scene = s; light = sun; reflections = mirror
        val size = session.cameraConfig.textureSize
        feedTextures = feeds.map { id ->
            Texture.Builder().width(size.width).height(size.height).levels(1).sampler(Texture.Sampler.SAMPLER_EXTERNAL)
                .format(Texture.InternalFormat.RGB8).importTexture(id.toLong()).build(e)
        }
        quad = IndexBuffer.Builder().indexCount(6).bufferType(IndexBuffer.Builder.IndexType.USHORT).build(e)
        quad.setBuffer(e, ByteBuffer.allocateDirect(12).order(ByteOrder.nativeOrder()).apply { asShortBuffer().put(shortArrayOf(0, 1, 2, 2, 1, 3)) })

        feedMaterial = material(e, "camera_feed")
        feedInstance = feedMaterial.defaultInstance
        show(0)
        feedVertices = vertices(e)
        // Corners of the screen, at its far end.
        feedVertices.setBufferAt(e, 0, floats(-1f, -1f, 1f, 1f, -1f, 1f, -1f, 1f, 1f, 1f, 1f, 1f))
        feedVertices.setBufferAt(e, 1, floats(0f, 0f, 1f, 0f, 0f, 1f, 1f, 1f))
        feedEntity = EntityManager.get().create()
        RenderableManager.Builder(1).geometry(0, RenderableManager.PrimitiveType.TRIANGLES, feedVertices, quad)
            .material(0, feedInstance).culling(false).castShadows(false).receiveShadows(false).priority(7).build(e, feedEntity)

        groundMaterial = material(e, "shadow_ground")
        groundInstance = catcher()
        groundVertices = vertices(e)
        groundVertices.setBufferAt(e, 0, floats(-1f, 0f, 1f, 1f, 0f, 1f, -1f, 0f, -1f, 1f, 0f, -1f))
        groundVertices.setBufferAt(e, 1, floats(0f, 0f, 1f, 0f, 0f, 1f, 1f, 1f))
        groundEntity = EntityManager.get().create()
        RenderableManager.Builder(1).boundingBox(Box(0f, 0f, 0f, 1f, 0.01f, 1f))
            .geometry(0, RenderableManager.PrimitiveType.TRIANGLES, groundVertices, quad)
            .material(0, groundInstance).castShadows(false).receiveShadows(true).build(e, groundEntity)
        // A wall's shadow stops sharply at the doorway and fades out the other way and upward.
        // Drawn before the floor and into the depth, so no floor is shaded behind it.
        wallInstance = catcher().apply { setDepthWrite(true) }
        wallVertices = vertices(e)
        wallEntity = EntityManager.get().create()
        RenderableManager.Builder(1).boundingBox(Box(0f, 0f, 0.5f, 1f, 0.01f, 0.5f))
            .geometry(0, RenderableManager.PrimitiveType.TRIANGLES, wallVertices, quad)
            .material(0, wallInstance).castShadows(false).receiveShadows(true).priority(3).build(e, wallEntity)
        light(e)
    }

    /** A surface that only shows the shadow falling on it. With soft shadows the renderer lets such a surface cast one too, unless both its sides are left out. */
    private fun catcher() = groundMaterial.createInstance().apply {
        setParameter("strength", SHADOW)
        setCullingMode(Material.CullingMode.BACK, Material.CullingMode.FRONT_AND_BACK)
    }

    private fun show(feed: Int) = feedInstance.setParameter(
        "feed", feedTextures[feed], TextureSampler(TextureSampler.MinFilter.LINEAR, TextureSampler.MagFilter.LINEAR, TextureSampler.WrapMode.CLAMP_TO_EDGE),
    )

    private fun material(e: Engine, name: String): Material {
        val b = app.assets.open("materials/$name.filamat").use { it.readBytes() }
        return Material.Builder().payload(ByteBuffer.allocateDirect(b.size).order(ByteOrder.nativeOrder()).put(b).apply { rewind() }, b.size).build(e)
    }

    private fun vertices(e: Engine) = VertexBuffer.Builder().vertexCount(4).bufferCount(3)
        .attribute(VertexBuffer.VertexAttribute.POSITION, 0, VertexBuffer.AttributeType.FLOAT3)
        .attribute(VertexBuffer.VertexAttribute.UV0, 1, VertexBuffer.AttributeType.FLOAT2)
        .attribute(VertexBuffer.VertexAttribute.TANGENTS, 2, VertexBuffer.AttributeType.FLOAT4).build(e)
        // Facing up, as a rotation (x, y, z, w) from the renderer's own +Z: shadows are nudged along it.
        .also { b -> b.setBufferAt(e, 2, floats(*FloatArray(16) { UP[it % 4] })) }

    private fun floats(vararg v: Float): ByteBuffer = ByteBuffer.allocateDirect(v.size * 4).order(ByteOrder.nativeOrder()).apply { asFloatBuffer().put(v) }

    fun resized(w: Int, h: Int, rotation: Int) {
        width = w; height = h
        session.setDisplayGeometry(rotation, w, h)
        uvStale = true
    }

    /** Takes the camera's newest picture at screen time [now]; false when there is none newer than the last one drawn. */
    fun update(now: Long): Boolean {
        val e = engine ?: return false
        if (width == 0) return false
        if (!running) {
            if (wanted && now - tried > RETRY_NS) { tried = now; resume() }
            return false
        }
        current()
        val f = try {
            session.update()
        } catch (t: Exception) {
            // The camera can be taken by a call or another app in mid-use.
            android.util.Log.w(TAG, "update", t)
            rest(); tried = now; say(RoomState.CAMERA_BUSY)
            return false
        }
        if (f.timestamp == 0L || f.timestamp == seen) {
            // ARCore can lose the camera without a word, and this session then never gets it back.
            // A first picture can be slow to come, so that one is only waited for.
            if (fresh == 0L) fresh = now
            if (now - fresh > STALL_NS) {
                say(RoomState.CAMERA_BUSY)
                if (seen != 0L) { pause(); onLost() }
            }
            return false
        }
        fresh = now
        // The screen's clock, not the picture's: cameras differ in what they count from and in what.
        val seconds = if (drawn == 0L) 0f else (now - drawn) / 1e9f
        drawn = now
        seen = f.timestamp
        frame = f
        feeds.indexOf(f.cameraTextureName).takeIf { it >= 0 }?.let(::show)
        if (uvStale || f.hasDisplayGeometryChanged()) {
            val uv = FloatArray(8)
            f.transformCoordinates2d(Coordinates2d.OPENGL_NORMALIZED_DEVICE_COORDINATES, CORNERS, Coordinates2d.TEXTURE_NORMALIZED, uv)
            feedVertices.setBufferAt(e, 1, floats(*uv))
            if (uvStale) scene?.addEntity(feedEntity)
            uvStale = false
        }
        if (f.camera.trackingState == TrackingState.TRACKING) {
            if (!placement.placed && ready) find(f)
            follow()
            readLight(f.lightEstimate, e)
            stands(placement.placed)
            say(if (standing) RoomState.STANDING else RoomState.LOOKING)
        } else {
            stands(false)
            say(
                when (f.camera.trackingFailureReason) {
                    TrackingFailureReason.INSUFFICIENT_LIGHT -> RoomState.TOO_DARK
                    TrackingFailureReason.EXCESSIVE_MOTION -> RoomState.TOO_FAST
                    TrackingFailureReason.INSUFFICIENT_FEATURES -> RoomState.TOO_PLAIN
                    TrackingFailureReason.CAMERA_UNAVAILABLE -> RoomState.CAMERA_BUSY
                    else -> RoomState.LOOKING
                },
            )
        }
        if (placement.placed) {
            act(if (standing) seconds else 0f, e)
            placement.step(seconds)
            ground(e)
            if (placement.height != told) { told = placement.height; onSize(told) }
        }
        return true
    }

    private fun stands(now: Boolean) {
        if (now == standing) return
        standing = now
        if (now) scene?.addEntity(groundEntity) else scene?.removeEntities(intArrayOf(groundEntity))
        shadeWall()
    }

    private fun shadeWall() {
        val now = standing && take != null
        if (now == walled) return
        walled = now
        if (now) scene?.addEntity(wallEntity) else scene?.removeEntities(intArrayOf(wallEntity))
    }

    /**
     * While a doorway is being pointed out the phone looks for walls too, and for depth where it can
     * measure it, which finds plain walls better. Both cost power, so only then.
     */
    fun seekWalls(on: Boolean) {
        if (closed) return
        pointing = on
        current()
        runCatching {
            session.configure(session.config.apply {
                planeFindingMode = if (on) Config.PlaneFindingMode.HORIZONTAL_AND_VERTICAL else Config.PlaneFindingMode.HORIZONTAL
                depthMode = if (on && session.isDepthModeSupported(Config.DepthMode.AUTOMATIC)) Config.DepthMode.AUTOMATIC else Config.DepthMode.DISABLED
            })
        }.onFailure { android.util.Log.w(TAG, "walls", it) }
    }

    /** The spot on the floor under [px], [py] on the screen; null above the horizon or too far off to be meant. */
    fun floorAt(px: Float, py: Float): FloatArray? {
        val f = frame?.takeIf { placement.placed && standing } ?: return null
        val eye = eye(f); val ray = ray(f, px, py) ?: return null
        if (ray[1] > -0.02f) return null
        // The floor goes on where the phone has not seen it: up to a wall's foot it seldom has.
        val k = (floor() - eye[1]) / ray[1]
        if (k <= 0f || k * sqrt(ray[0] * ray[0] + ray[2] * ray[2]) > FARTHEST) return null
        return FloatArray(3) { eye[it] + ray[it] * k }
    }

    /** The lowest real surface found: a model may be standing on a table. */
    private fun floor(): Float = session.getAllTrackables(Plane::class.java)
        .filter { it.trackingState == TrackingState.TRACKING && it.subsumedBy == null && it.type == Plane.Type.HORIZONTAL_UPWARD_FACING && max(it.extentX, it.extentZ) > ENOUGH_FLOOR }
        .minOfOrNull { it.centerPose.ty() }?.coerceAtMost(placement.y) ?: placement.y

    /** The doorway at [edge], when the phone has seen the wall that ends there; else the person shows it with a second spot. */
    fun doorwayAt(edge: FloatArray): Doorway? {
        val f = frame ?: return null
        val walls = session.getAllTrackables(Plane::class.java)
            .filter { it.trackingState == TrackingState.TRACKING && it.subsumedBy == null && it.type == Plane.Type.VERTICAL }
            .map { p ->
                val points = p.polygon.let { b -> b.rewind(); List(b.remaining() / 2) { p.centerPose.transformPoint(floatArrayOf(b.get(), 0f, b.get())) } }
                SeenWall(p.centerPose.translation, p.centerPose.yAxis, points)
            }
        return Doorway.fromWalls(edge, eye(f), walls)
    }

    /** The doorway between two spots on the floor: the wall's end, and one farther back along it. */
    fun doorway(edge: FloatArray, back: FloatArray): Doorway? = frame?.let { Doorway.fromTaps(edge, back, eye(it)) }

    /** Plays the doorway scene from its start, with the figure as tall as a person. */
    fun play(d: Doorway) {
        placement.setSize(RoomPlacement.BIG)
        take = DoorwayTake(d, walkSpeed, placement.back)
        into = 0f; cued = null
        engine?.let { wall(it, d) }
        shadeWall()
        hold(d.edge)
    }

    /** The same scene once more, where the phone now knows the doorway to be. */
    fun again() { into = 0f; cued = null }

    /** Leaves the scene; the figure stays where it is. */
    fun endTake() { take = null; shadeWall() }

    /** The move the scene asks for, once each time it changes, with how long the change takes. */
    fun cue(): Pair<String, Float>? = cue.also { cue = null }

    private fun act(seconds: Float, e: Engine) {
        val t = take ?: return
        into += seconds
        val s = t.at(into, placement.height)
        placement.stand(s.x, t.doorway.edge[1], s.z, s.yaw)
        if (s.move != cued) { cue = s.move to if (cued == null) 0f else s.fade; cued = s.move }
        wallPlace(e, t.doorway)
    }

    /** The wall's quad runs from the doorway's edge back along the wall and up from the floor, whichever side that is. */
    private fun wall(e: Engine, d: Doorway) {
        val from = if (d.opensLeft) 0f else -1f
        wallVertices.setBufferAt(e, 0, floats(from, 0f, 1f, from + 1f, 0f, 1f, from, 0f, 0f, from + 1f, 0f, 0f))
        val a = if (d.opensLeft) 0.5f else 0f; val b = a + 0.5f
        wallVertices.setBufferAt(e, 1, floats(a, 1f, b, 1f, a, 0.5f, b, 0.5f))
    }

    private fun wallPlace(e: Engine, d: Doorway) {
        // Its own X runs along the wall so that X, out of the wall and up make a right-handed set.
        val side = if (d.opensLeft) -1f else 1f
        val r = placement.height * WALL_REACH
        val tm = e.transformManager
        tm.setTransform(tm.getInstance(wallEntity), floatArrayOf(
            side * d.along[0] * r, 0f, side * d.along[2] * r, 0f, d.out[0], 0f, d.out[2], 0f, 0f, r, 0f, 0f,
            d.edge[0] + d.out[0] * 0.002f, d.edge[1], d.edge[2] + d.out[2] * 0.002f, 1f,
        ))
    }

    /** Stands the model on the first real surface that comes under the middle of the screen. */
    private fun find(f: Frame) {
        val hit = f.hitTest(width / 2f, height * 0.6f).firstOrNull { h ->
            val p = h.trackable
            p is Plane && p.type == Plane.Type.HORIZONTAL_UPWARD_FACING && p.isPoseInPolygon(h.hitPose) && max(p.extentX, p.extentZ) > ENOUGH_FLOOR
        } ?: return
        surface = hit.trackable as Plane
        placement.place(hit.hitPose.translation, f.camera.pose.translation)
        hold(floatArrayOf(placement.x, placement.y, placement.z))
    }

    private fun lens(f: Frame): FloatArray {
        val p = FloatArray(16); val v = FloatArray(16)
        f.camera.getProjectionMatrix(p, 0, NEAR, FAR)
        f.camera.getViewMatrix(v, 0)
        return FloatArray(16).also { Matrix.multiplyMM(it, 0, p, 0, v, 0) }
    }

    private fun eye(f: Frame): FloatArray = f.camera.pose.translation

    /** From the phone through [px], [py] on the screen. */
    private fun ray(f: Frame, px: Float, py: Float): FloatArray? {
        val back = FloatArray(16)
        if (!Matrix.invertM(back, 0, lens(f), 0)) return null
        val at = FloatArray(4)
        Matrix.multiplyMV(at, 0, back, 0, floatArrayOf(px / width * 2f - 1f, 1f - py / height * 2f, 1f, 1f), 0)
        val eye = eye(f)
        return FloatArray(3) { at[it] / at[3] - eye[it] }
    }

    /** Where the model's foot is on the screen, which may be past its edge; null when the model is out of sight. */
    fun foot(): FloatArray? = onScreen(floatArrayOf(placement.x, placement.y, placement.z))

    /** Where a spot in the room is on the screen; null when it is out of sight. */
    fun onScreen(at: FloatArray): FloatArray? {
        val f = frame?.takeIf { placement.placed } ?: return null
        val c = FloatArray(4)
        Matrix.multiplyMV(c, 0, lens(f), 0, floatArrayOf(at[0], at[1], at[2], 1f), 0)
        if (c[3] <= 0f) return null
        val x = (c[0] / c[3] + 1f) / 2f * width; val y = (1f - c[1] / c[3]) / 2f * height
        // More than a screen away it is out of sight, however big.
        return floatArrayOf(x, y).takeIf { x > -width && x < 2 * width && y > -height && y < 2 * height }
    }

    /** Slides the model's foot to the surface seen at [px], [py] on the screen, or past its edge. */
    fun drag(px: Float, py: Float) {
        val f = frame ?: return
        if (!placement.placed || f.camera.trackingState != TrackingState.TRACKING) return
        val eye = eye(f); val ray = ray(f, px, py) ?: return
        // A surface the phone has since joined to a bigger one is known by the bigger one.
        while (true) surface = surface?.subsumedBy ?: break
        val hits = f.hitTest(eye, 0, ray, 0).filter { (it.trackable as? Plane)?.type == Plane.Type.HORIZONTAL_UPWARD_FACING }
        // Past the edge of what has been seen, the surface it stands on is taken to go on.
        val hit = hits.firstOrNull { (it.trackable as Plane).isPoseInPolygon(it.hitPose) } ?: hits.firstOrNull { it.trackable == surface } ?: return
        if (hit.distance > FARTHEST) return
        surface = hit.trackable as Plane
        placement.moveTo(hit.hitPose.translation)
        hold(hit.hitPose.translation)
    }

    /** Ties the model to this spot, so it stays put as the phone learns the room better. */
    private fun hold(at: FloatArray) {
        anchor?.detach()
        anchor = runCatching { session.createAnchor(Pose.makeTranslation(at)) }.getOrNull()
        stood = at.copyOf()
    }

    private fun follow() {
        val a = anchor?.takeIf { it.trackingState == TrackingState.TRACKING } ?: return
        val last = stood ?: return
        val now = a.pose.translation
        placement.shift(now[0] - last[0], now[1] - last[1], now[2] - last[2])
        take = take?.moved(now[0] - last[0], now[1] - last[1], now[2] - last[2])
        stood = now
    }

    private fun ground(e: Engine) {
        val r = placement.reach * GROUND_REACH
        val tm = e.transformManager
        tm.setTransform(tm.getInstance(groundEntity), floatArrayOf(r, 0f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 0f, r, 0f, placement.x, placement.y + 0.001f, placement.z, 1f))
    }

    fun aim(camera: Camera) {
        val f = frame ?: return
        val p = FloatArray(16)
        f.camera.getProjectionMatrix(p, 0, NEAR, FAR)
        camera.setCustomProjection(DoubleArray(16) { p[it].toDouble() }, NEAR.toDouble(), FAR.toDouble())
        val m = FloatArray(16)
        f.camera.displayOrientedPose.toMatrix(m, 0)
        camera.setModelMatrix(m)
    }

    private fun readLight(l: LightEstimate, e: Engine) {
        if (l.state != LightEstimate.State.VALID) return
        val k = if (lit) 0.12f else 1f
        lit = true
        val d = l.environmentalHdrMainLightDirection
        val c = l.environmentalHdrMainLightIntensity
        val b = l.environmentalHdrAmbientSphericalHarmonics
        for (i in 0..2) { key[i] += (d[i] - key[i]) * k; keyColor[i] += (c[i] - keyColor[i]) * k }
        for (i in bands.indices) bands[i] += (b[i] * BASIS[i / 3] - bands[i]) * k
        if (sinceAmbient++ % AMBIENT_EVERY == 0) light(e)
    }

    /** Hands the room's light to the renderer. */
    private fun light(e: Engine) {
        val lm = e.lightManager
        val li = lm.getInstance(light)
        // A light on the horizon would throw the shadow out of sight; lifted, it still falls the right way.
        val up = max(key[1], LOWEST_LIGHT * sqrt(key[0] * key[0] + key[2] * key[2]))
        lm.setDirection(li, -key[0], -up, -key[2])
        val strong = max(max(keyColor[0], keyColor[1]), max(keyColor[2], 0.05f))
        lm.setColor(li, keyColor[0] / strong, keyColor[1] / strong, keyColor[2] / strong)
        lm.setIntensity(li, (strong * UNIT_LUX).coerceAtMost(MOST_KEY))
        // The studio's reflections follow the room's brightness: the bands are scaled to an average of 1.
        val average = if (lit) max((bands[0] + bands[1] + bands[2]) / 3f, DIMMEST) else 0.5f
        val sh = if (lit) FloatArray(27) { bands[it] / average } else FloatArray(27) { if (it < 3) 1f else 0f }
        val next = IndirectLight.Builder().reflections(reflections!!).irradiance(3, sh).intensity(average * UNIT_LUX).build(e)
        scene?.indirectLight = next
        ambient?.let(e::destroyIndirectLight)
        ambient = next
    }

    private fun say(s: RoomState) { if (s != state) { state = s; onState(s) } }

    /** Takes everything of this room out of the renderer, before the renderer's engine goes. */
    fun detach() {
        val e = engine ?: return
        engine = null
        scene?.removeEntities(intArrayOf(feedEntity, groundEntity, wallEntity))
        scene?.indirectLight = null
        ambient?.let(e::destroyIndirectLight); ambient = null
        for (entity in intArrayOf(feedEntity, groundEntity, wallEntity)) { e.destroyEntity(entity); EntityManager.get().destroy(entity) }
        e.destroyMaterialInstance(groundInstance); e.destroyMaterialInstance(wallInstance)
        e.destroyMaterial(feedMaterial); e.destroyMaterial(groundMaterial)
        e.destroyVertexBuffer(feedVertices); e.destroyVertexBuffer(groundVertices); e.destroyVertexBuffer(wallVertices); e.destroyIndexBuffer(quad)
        feedTextures.forEach(e::destroyTexture)
        scene = null
    }

    /** Closes the camera. The renderer's engine must be gone, since it shares this OpenGL context. */
    fun close() {
        if (closed) return
        pause()
        closed = true
        anchor?.detach()
        current()
        GLES20.glDeleteTextures(FEEDS, feeds, 0)
        releaseGl()
        // Closing takes a second or so, which the screen should not wait for.
        thread(name = "ar-close") { session.close() }
    }

    private fun releaseGl() {
        EGL14.eglMakeCurrent(egl, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
        EGL14.eglDestroySurface(egl, pixel)
        EGL14.eglDestroyContext(egl, gl)
    }

    private companion object {
        const val TAG = "ArRoom"
        const val ES3_BIT = 0x40
        const val NEAR = 0.05f
        const val FAR = 30f
        /** Textures the camera writes in turn, so the one being drawn is never the one being written. */
        const val FEEDS = 4
        val UP = floatArrayOf(-0.70710677f, 0f, 0f, 0.70710677f)
        val CORNERS = floatArrayOf(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f)
        /** Meters across that a surface must have been seen before the model stands on it. */
        const val ENOUGH_FLOOR = 0.25f
        const val FARTHEST = 12f
        const val RETRY_NS = 1_000_000_000L
        const val STALL_NS = 4_000_000_000L
        const val SHADOW = 0.6f
        /** The shadow's floor reaches this many model lengths out from its foot. */
        const val GROUND_REACH = 1.6f
        /** The wall's shadow is whole up to 0.6 of this many heights from the foot of the doorway. */
        const val WALL_REACH = 1.7f
        /** At least this much height per length along the ground: about 35 degrees up. */
        const val LOWEST_LIGHT = 0.7f
        /** ARCore's brightness 1 in the renderer's units, at its default exposure (f/16, 1/125 s, ISO 100). */
        const val UNIT_LUX = 39_300f
        const val MOST_KEY = 160_000f
        const val DIMMEST = 0.12f
        const val AMBIENT_EVERY = 4
        /** Spherical harmonics basis times the cosine lobe, over pi: ARCore gives radiance, the renderer wants irradiance. */
        val BASIS = floatArrayOf(0.282095f, -0.325735f, 0.325735f, -0.325735f, 0.273137f, -0.273137f, 0.078848f, -0.273137f, 0.136569f)
    }
}
