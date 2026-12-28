package com.guaardvark.mobile.ui.model3d

import android.content.Context
import android.view.Choreographer
import android.view.Surface
import android.view.SurfaceView
import com.google.android.filament.Camera
import com.google.android.filament.ColorGrading
import com.google.android.filament.Engine
import com.google.android.filament.EntityManager
import com.google.android.filament.Filament
import com.google.android.filament.IndirectLight
import com.google.android.filament.LightManager
import com.google.android.filament.MaterialInstance
import com.google.android.filament.Skybox
import com.google.android.filament.SwapChain
import com.google.android.filament.Texture
import com.google.android.filament.ToneMapper
import com.google.android.filament.View
import com.google.android.filament.Viewport
import com.google.android.filament.android.DisplayHelper
import com.google.android.filament.android.UiHelper
import com.google.android.filament.gltfio.AssetLoader
import com.google.android.filament.gltfio.FilamentAsset
import com.google.android.filament.gltfio.Gltfio
import com.google.android.filament.gltfio.ResourceLoader
import com.google.android.filament.gltfio.UbershaderProvider
import com.google.android.filament.utils.IBLPrefilterContext
import com.google.android.filament.utils.Utils
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.sin

/**
 * Draws one .glb with Filament on [surface]. Every call, the frame callback included, is on the
 * main thread, which owns the engine. Frames are drawn only while something moves or loads, so a
 * model left on screen costs the graphics chip nothing. With a [room] the model stands in the
 * camera's picture instead of on a dark ground, and a frame is drawn for every picture that comes;
 * the room outlives the renderer, and whoever made it closes it afterwards.
 */
class ModelRenderer(
    context: Context,
    private val surface: SurfaceView,
    private val room: ArRoom? = null,
    private val onReady: () -> Unit,
) {
    val orbit = OrbitView()

    private val engine: Engine
    private val renderer: com.google.android.filament.Renderer
    private val scene: com.google.android.filament.Scene
    private val view: View
    private val camera: Camera
    private val cameraEntity: Int
    private val light: Int
    private val skybox: Skybox?
    private val grading: ColorGrading
    private val reflections: Texture
    private val ambient: IndirectLight?
    private val materials: UbershaderProvider
    private val assets: AssetLoader
    private val resources: ResourceLoader
    private val ui = UiHelper(UiHelper.ContextErrorPolicy.DONT_CHECK)
    private val display = DisplayHelper(context)
    private var swapChain: SwapChain? = null

    private var asset: FilamentAsset? = null
    private var shown = false
    private var inScene = false
    private var center = floatArrayOf(0f, 0f, 0f)
    private var clay: List<Pair<MaterialInstance, MaterialInstance>> = emptyList()
    private var clayOn = false
    private var moves: FigureMoves? = null
    private var move: String? = null

    /** Frames still to draw after the last change; a few, so smoothing and shadows settle. */
    private var owed = 0
    private var ticking = false
    private var last = 0L
    private var destroyed = false
    private var turned = Surface.ROTATION_0

    init {
        Filament.init(); Gltfio.init(); Utils.init()
        // The camera's picture comes in through OpenGL, so a room needs that and not Vulkan.
        engine = room?.let { Engine.Builder().backend(Engine.Backend.OPENGL).sharedContext(it.gl).build() } ?: Engine.create()
        try {
            renderer = engine.createRenderer()
            scene = engine.createScene()
            view = engine.createView()
            cameraEntity = EntityManager.get().create()
            camera = engine.createCamera(cameraEntity)
            view.scene = scene
            view.camera = camera
            view.multiSampleAntiAliasingOptions = view.multiSampleAntiAliasingOptions.apply { enabled = true }
            view.ambientOcclusionOptions = view.ambientOcclusionOptions.apply { enabled = true; radius = 0.025f; intensity = 0.7f }
            // A slower phone draws fewer pixels rather than fewer frames.
            view.dynamicResolutionOptions = view.dynamicResolutionOptions.apply { enabled = room == null; minScale = 0.5f; quality = View.QualityLevel.MEDIUM }
            if (room != null) view.shadowType = View.ShadowType.PCSS
            // Keeps the texture's own colors; the film curves meant for photographs darken them.
            grading = ColorGrading.Builder().toneMapper(ToneMapper.PBRNeutral()).build(engine)
            view.colorGrading = grading
            skybox = if (room == null) Skybox.Builder().color(BACKGROUND, BACKGROUND, BACKGROUND * 1.12f, 1f).build(engine) else null
            scene.skybox = skybox

            reflections = studio()
            ambient = if (room == null) IndirectLight.Builder().reflections(reflections).intensity(AMBIENT_LUX).build(engine) else null
            ambient?.let { scene.indirectLight = it }
            light = EntityManager.get().create()
            LightManager.Builder(LightManager.Type.DIRECTIONAL)
                .color(1f, 0.97f, 0.93f).intensity(KEY_LUX).direction(-0.55f, -0.75f, -0.85f).castShadows(true)
                .apply {
                    // The light of a room comes from windows and lamps of some size, so its shadows have soft edges.
                    if (room != null) shadowOptions(LightManager.ShadowOptions().apply { mapSize = 2048; shadowBulbRadius = 0.12f })
                }
                .build(engine, light)
            scene.addEntity(light)
            room?.attach(engine, scene, light, reflections)

            materials = UbershaderProvider(engine)
            assets = AssetLoader(engine, materials, EntityManager.get())
            resources = ResourceLoader(engine, true)

            ui.isOpaque = true
            ui.renderCallback = object : UiHelper.RendererCallback {
                override fun onNativeWindowChanged(s: Surface) {
                    swapChain?.let(engine::destroySwapChain)
                    swapChain = engine.createSwapChain(s, ui.swapChainFlags)
                    surface.display?.let { display.attach(renderer, it) }
                    draw()
                }

                override fun onDetachedFromSurface() {
                    display.detach()
                    swapChain?.let { engine.destroySwapChain(it); engine.flushAndWait() }
                    swapChain = null
                }

                override fun onResized(width: Int, height: Int) {
                    view.viewport = Viewport(0, 0, width, height)
                    orbit.setAspect(width.toFloat() / height.coerceAtLeast(1))
                    turned = rotation()
                    room?.resized(width, height, turned)
                    draw()
                }
            }
            ui.attachTo(surface)
        } catch (t: Throwable) {
            // Nobody holds this renderer yet, so nobody else could give the graphics memory back.
            engine.destroy()
            throw t
        }
    }

    /** Reads the model from [glb]; false when it is not one this renderer reads. [onReady] follows once it is on screen. */
    fun load(glb: ByteBuffer): Boolean {
        val a = assets.createAsset(glb) ?: return false
        asset = a
        a.boundingBox.let { b ->
            center = b.center
            val h = b.halfExtent
            orbit.setModel(h[0], h[1], h[2])
            room?.placement?.setModel(center, h)
        }
        if (!resources.asyncBeginLoad(a)) return false
        draw()
        return true
    }

    /** One matte gray over every surface, to read the shape without its texture. */
    fun setClay(on: Boolean) {
        if (on == clayOn) return
        clayOn = on
        if (shown) applyClay()
        draw()
    }

    /** What the figure does, over and over; null stands still. A model without moves of its own ignores it. */
    fun play(name: String?) {
        move = name
        moves?.play(name)
        draw()
    }

    /** Asks for the next frames; call after anything changed. */
    fun draw() {
        owed = SETTLE_FRAMES
        if (!ticking && !destroyed) {
            ticking = true
            last = 0L
            Choreographer.getInstance().postFrameCallback(frame)
        }
    }

    private val frame = object : Choreographer.FrameCallback {
        override fun doFrame(now: Long) {
            if (destroyed || !ui.isReadyToRender || swapChain == null) { ticking = false; return }
            val loading = !shown && asset != null
            if (loading) {
                resources.asyncUpdateLoad()
                if (resources.asyncGetLoadProgress() >= 1f) show()
            }
            if (room != null) {
                owed = SETTLE_FRAMES
                // From one side to the other the screen turns without a change of size.
                if (rotation() != turned) { turned = rotation(); view.viewport.let { room.resized(it.width, it.height, turned) } }
                // Between two camera pictures there is nothing new to draw.
                if (!room.update(now)) { Choreographer.getInstance().postFrameCallback(this); return }
            }
            val seconds = if (last == 0L) 0f else (now - last) / 1e9f
            last = now
            val moving = room == null && shown && orbit.step(seconds)
            room?.cue()?.let { (name, fade) -> moves?.play(name, fade) }
            val acting = moves?.step(seconds.coerceAtMost(LONGEST_STEP)) == true
            if (moving || acting || loading) owed = SETTLE_FRAMES
            place()
            if (renderer.beginFrame(swapChain!!, now)) {
                renderer.render(view)
                renderer.endFrame()
                owed--
            }
            if (owed > 0) Choreographer.getInstance().postFrameCallback(this) else ticking = false
        }
    }

    private fun rotation() = surface.display?.rotation ?: Surface.ROTATION_0

    private fun show() {
        val a = asset ?: return
        shown = true
        moves = FigureMoves.of(engine, a)?.also { it.play(move) }
        room?.let { r -> r.ready = true; moves?.let { r.walkSpeed = it.walkSpeed } }
        a.releaseSourceData()
        if (clayOn) applyClay()
        orbit.arrive()
        onReady()
    }

    private fun place() {
        asset?.let { a ->
            val tm = engine.transformManager
            tm.setTransform(tm.getInstance(a.root), room?.placement?.modelMatrix() ?: orbit.modelMatrix(center))
            val visible = shown && room?.shows != false
            if (visible != inScene) {
                inScene = visible
                if (visible) scene.addEntities(a.entities) else scene.removeEntities(a.entities)
            }
        }
        if (room != null) { room.aim(camera); return }
        val e = orbit.eye()
        camera.lookAt(
            (e[0] + orbit.panX).toDouble(), (e[1] + orbit.panY).toDouble(), e[2].toDouble(),
            orbit.panX.toDouble(), orbit.panY.toDouble(), 0.0, 0.0, 1.0, 0.0,
        )
        val v = view.viewport
        val aspect = v.width.toDouble() / v.height.coerceAtLeast(1)
        camera.setProjection(OrbitView.FOV, aspect, orbit.distance / 50.0, orbit.distance * 20.0, Camera.Fov.VERTICAL)
        camera.setShift(0.0, orbit.lift.toDouble())
    }

    private fun applyClay() {
        val a = asset ?: return
        val rm = engine.renderableManager
        if (clayOn && clay.isEmpty()) {
            clay = a.instance.materialInstances.map { original ->
                original to MaterialInstance.duplicate(original, "clay").apply {
                    val has = material::hasParameter
                    if (has("baseColorIndex")) setParameter("baseColorIndex", -1)
                    if (has("metallicRoughnessIndex")) setParameter("metallicRoughnessIndex", -1)
                    if (has("baseColorFactor")) setParameter("baseColorFactor", CLAY[0], CLAY[1], CLAY[2], 1f)
                    if (has("metallicFactor")) setParameter("metallicFactor", 0f)
                    if (has("roughnessFactor")) setParameter("roughnessFactor", 0.85f)
                }
            }
        }
        a.renderableEntities.forEach { e ->
            val ri = rm.getInstance(e)
            for (p in 0 until rm.getPrimitiveCount(ri)) {
                val now = rm.getMaterialInstanceAt(ri, p).nativeObject
                val swap = clay.firstOrNull { (o, c) -> (if (clayOn) o else c).nativeObject == now } ?: continue
                rm.setMaterialInstanceAt(ri, p, if (clayOn) swap.second else swap.first)
            }
        }
    }

    /**
     * The room the model stands in, painted in code: a big soft light to the front and one side, a
     * cooler one opposite, two strips behind for an edge, over a gray that darkens to the floor.
     */
    private fun studio(): Texture {
        // 256 wide, so 9 mip levels.
        val w = 256; val h = 128
        val px = ByteBuffer.allocateDirect(w * h * 4 * 4).order(ByteOrder.nativeOrder())
        val f = px.asFloatBuffer()
        for (y in 0 until h) {
            val up = PI / 2 - PI * (y + 0.5) / h
            for (x in 0 until w) {
                // The image's middle column (0) lights the side that faces the person; + is to their left.
                val around = 2 * PI * (x + 0.5) / w - PI
                var r = 0.16 + 0.34 * (sin(up) * 0.5 + 0.5)
                var g = r; var b = r * 1.03
                fun lamp(at: Double, height: Double, wide: Double, tall: Double, power: Double, tint: DoubleArray) {
                    var d = around - at
                    while (d > PI) d -= 2 * PI
                    while (d < -PI) d += 2 * PI
                    val dx = d * cos(up) / wide; val dy = (up - height) / tall
                    val e = exp(-(dx * dx * dx * dx + dy * dy * dy * dy)) * power
                    r += e * tint[0]; g += e * tint[1]; b += e * tint[2]
                }
                lamp(-0.8, 0.7, 0.6, 0.5, 9.0, WARM)
                lamp(0.95, 0.35, 0.65, 0.6, 4.0, COOL)
                // Straight ahead and low: glossy paint seen head-on mirrors this, not a dark room.
                lamp(0.0, 0.1, 0.5, 0.35, 1.6, COOL)
                // Two strips behind draw the edge of a dark thing against the dark ground.
                lamp(PI - 0.7, 0.4, 0.22, 0.8, 7.0, COOL)
                lamp(PI + 0.7, 0.4, 0.22, 0.8, 7.0, COOL)
                f.put(r.toFloat()).put(g.toFloat()).put(b.toFloat()).put(1f)
            }
        }
        f.rewind()
        val flat = Texture.Builder().width(w).height(h).levels(9).sampler(Texture.Sampler.SAMPLER_2D)
            .format(Texture.InternalFormat.RGBA16F).usage(Texture.Usage.DEFAULT or Texture.Usage.GEN_MIPMAPPABLE).build(engine)
        flat.setImage(engine, 0, Texture.PixelBufferDescriptor(px, Texture.Format.RGBA, Texture.Type.FLOAT))
        flat.generateMipmaps(engine)
        val context = IBLPrefilterContext(engine)
        val toCube = IBLPrefilterContext.EquirectangularToCubemap(context)
        val filter = IBLPrefilterContext.SpecularFilter(context)
        val cube = toCube.run(flat)
        val result = filter.run(cube)
        engine.destroyTexture(flat)
        engine.destroyTexture(cube)
        filter.destroy(); toCube.destroy(); context.destroy()
        return result
    }

    fun destroy() {
        if (destroyed) return
        destroyed = true
        Choreographer.getInstance().removeFrameCallback(frame)
        ui.detach()
        resources.asyncCancelLoad()
        resources.evictResourceData()
        // The model first: destroying a material a surface still wears stops the app.
        asset?.let { scene.removeEntities(it.entities); assets.destroyAsset(it) }
        clay.forEach { engine.destroyMaterialInstance(it.second) }
        assets.destroy()
        materials.destroyMaterials()
        materials.destroy()
        resources.destroy()
        room?.detach()
        engine.destroyEntity(light)
        ambient?.let(engine::destroyIndirectLight)
        engine.destroyTexture(reflections)
        skybox?.let(engine::destroySkybox)
        engine.destroyRenderer(renderer)
        engine.destroyView(view)
        engine.destroyColorGrading(grading)
        engine.destroyScene(scene)
        engine.destroyCameraComponent(cameraEntity)
        EntityManager.get().destroy(cameraEntity)
        EntityManager.get().destroy(light)
        engine.destroy()
    }

    private companion object {
        const val SETTLE_FRAMES = 4
        /** A held-up frame carries a move on by no more than this, in seconds. */
        const val LONGEST_STEP = 0.1f
        const val BACKGROUND = 0.018f
        const val AMBIENT_LUX = 28_000f
        const val KEY_LUX = 50_000f
        /** GlbViewer.jsx CLAY_COLOR (0xb9b4ac) in linear light, taken down for this brighter room. */
        val CLAY = floatArrayOf(0.34f, 0.32f, 0.29f)
        val WARM = doubleArrayOf(1.0, 0.95, 0.88)
        val COOL = doubleArrayOf(0.85, 0.93, 1.0)
    }
}
