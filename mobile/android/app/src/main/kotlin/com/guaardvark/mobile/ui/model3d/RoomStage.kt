package com.guaardvark.mobile.ui.model3d

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.view.SurfaceView
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.StringRes
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateRotation
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import androidx.core.net.toUri
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.google.ar.core.ArCoreApk
import com.google.ar.core.exceptions.UnavailableDeviceNotCompatibleException
import com.google.ar.core.exceptions.UnavailableException
import com.google.ar.core.exceptions.UnavailableUserDeclinedInstallationException
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.ui.common.findActivity
import java.io.RandomAccessFile
import java.nio.channels.FileChannel
import java.util.Locale
import kotlinx.coroutines.delay

private const val AR_SERVICE = "com.google.ar.core"
private const val AR_SERVICE_PAGE = "https://play.google.com/store/apps/details?id=$AR_SERVICE"
private const val GOOGLE_PRIVACY = "https://policies.google.com/privacy"

/** What this phone is known to do with AR, read from the phone alone: nothing here goes online. */
object ArSupport {
    private fun prefs(c: Context) = c.getSharedPreferences("gx_ar", Context.MODE_PRIVATE)

    /**
     * Whether to offer the room at all. Google's list of AR phones is online, so a phone without the
     * AR service is judged by what AR cannot do without (a camera, a gyroscope and a store to get the
     * service from) and asked about properly only once the person presses the button.
     */
    fun offered(c: Context): Boolean {
        val pm = c.packageManager
        if (System.currentTimeMillis() - prefs(c).getLong("refusedAt", 0) < REFUSED_FOR_MS) return false
        if (!pm.hasSystemFeature(PackageManager.FEATURE_CAMERA) || !pm.hasSystemFeature(PackageManager.FEATURE_SENSOR_GYROSCOPE)) return false
        return installed(pm, AR_SERVICE) || installed(pm, "com.android.vending")
    }

    private fun installed(pm: PackageManager, name: String) = runCatching { pm.getApplicationInfo(name, 0).enabled }.getOrDefault(false)

    /** Google said this phone cannot do AR. Its list grows, so the button comes back after a while. */
    fun refuse(c: Context) = prefs(c).edit { putLong("refusedAt", System.currentTimeMillis()) }
    fun told(c: Context) = prefs(c).getBoolean("told", false)
    fun tell(c: Context) = prefs(c).edit { putBoolean("told", true) }
}

private enum class RoomStep { NOTICE, SERVICE, CAMERA, ROOM }
/** Why the room did not open, and what a press of the button under it does. */
private enum class RoomTrouble(@param:StringRes val text: Int) {
    CAMERA_OFF(R.string.ar_camera_refused), DECLINED(R.string.ar_declined), UNSUPPORTED(R.string.ar_unsupported),
    UNKNOWN(R.string.ar_unknown), FAILED(R.string.ar_failed),
}

/**
 * The model of [ask] in the person's own room. Asks for what it needs one thing at a time, says
 * why, and goes on by itself; [onLeave] goes back to the plain viewer.
 */
@Composable
fun RoomStage(ask: RoomAsk, onLeave: () -> Unit) {
    val context = LocalContext.current
    val activity = context.findActivity()
    var step by rememberSaveable { mutableStateOf(if (ArSupport.told(context)) RoomStep.SERVICE else RoomStep.NOTICE) }
    var trouble by rememberSaveable { mutableStateOf<RoomTrouble?>(null) }
    var round by remember { mutableIntStateOf(0) }
    fun allowed() = ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> if (ok) step = RoomStep.ROOM else trouble = RoomTrouble.CAMERA_OFF }
    BackHandler(onBack = onLeave)

    Box(Modifier.fillMaxSize().background(Color.Black).testTag("roomStage")) {
        val wrong = trouble
        when {
            wrong != null -> {
                RoomMessage(stringResource(wrong.text)) {
                    when (wrong) {
                        RoomTrouble.UNSUPPORTED -> Unit
                        RoomTrouble.CAMERA_OFF -> Button(onClick = {
                            context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
                        }) { Text(stringResource(R.string.open_system_settings)) }
                        else -> Button(onClick = { trouble = null; step = RoomStep.SERVICE }) { Text(tr("common.retry")) }
                    }
                }
                // Back from the phone's settings with the camera allowed: go on without another press.
                if (wrong == RoomTrouble.CAMERA_OFF) LifecycleResumeEffect(Unit) {
                    if (allowed()) { trouble = null; step = RoomStep.ROOM }
                    onPauseOrDispose { }
                }
            }
            step == RoomStep.NOTICE -> RoomMessage(stringResource(R.string.ar_notice)) {
                Button(onClick = { ArSupport.tell(context); step = RoomStep.SERVICE }, Modifier.testTag("roomGoOn")) { Text(tr("dialogs.firstRunProfile.continue")) }
                ArLinks(Color.White)
            }
            step == RoomStep.CAMERA || !allowed() && step == RoomStep.ROOM -> LaunchedEffect(Unit) { if (allowed()) step = RoomStep.ROOM else camera.launch(Manifest.permission.CAMERA) }
            step == RoomStep.SERVICE -> {
                CircularProgressIndicator(Modifier.align(Alignment.Center), color = Color.White)
                ArServiceCheck(activity, { step = RoomStep.CAMERA }) { if (it == RoomTrouble.UNSUPPORTED) ArSupport.refuse(context); trouble = it }
            }
            activity != null -> key(round) { Room(activity, ask, { round++ }) { trouble = it } }
        }
        // Over the room its own bar has this button.
        if (wrong != null || step != RoomStep.ROOM) BackButton(onLeave, Modifier.align(Alignment.TopStart).safeDrawingPadding().padding(4.dp))
        else BackButton(onLeave, Modifier.align(Alignment.TopStart).safeDrawingPadding().padding(4.dp).background(Color(0x59000000), RoundedCornerShape(50)))
    }
}

/** Google's store page of the AR service and its privacy policy, which its terms ask an app to link. */
@Composable
fun ArLinks(color: Color) {
    val context = LocalContext.current
    fun open(url: String) { runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, url.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }
    TextButton(onClick = { open(AR_SERVICE_PAGE) }) { Text("Google Play Services for AR", color = color) }
    TextButton(onClick = { open(GOOGLE_PRIVACY) }) { Text(stringResource(R.string.ar_google_privacy), color = color) }
}

@Composable
private fun BackButton(onLeave: () -> Unit, modifier: Modifier) =
    IconButton(onClick = onLeave, modifier.testTag("roomBack")) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, stringResource(R.string.back), tint = Color.White) }

@Composable
private fun RoomMessage(text: String, buttons: @Composable () -> Unit) {
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp, vertical = 64.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically),
    ) {
        Text(text, Modifier.widthIn(max = 420.dp).testTag("roomMessage"), color = Color.White, style = MaterialTheme.typography.bodyLarge)
        buttons()
    }
}

/** Makes sure Google's AR service is on the phone and new enough; the store's own page installs it. */
@Composable
private fun ArServiceCheck(activity: Activity?, onReady: () -> Unit, onTrouble: (RoomTrouble) -> Unit) {
    // Asking the store shows its page over this one and pauses it; the answer is read on the way back.
    var asked by rememberSaveable { mutableStateOf(false) }
    var resumed by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) { resumed++; onPauseOrDispose { } }
    LaunchedEffect(resumed) {
        if (resumed == 0) return@LaunchedEffect
        if (activity == null) { onTrouble(RoomTrouble.FAILED); return@LaunchedEffect }
        val api = ArCoreApk.getInstance()
        var known = api.checkAvailability(activity)
        var waited = 0
        while (known.isTransient && waited < CHECK_MS) { delay(200); waited += 200; known = api.checkAvailability(activity) }
        when {
            known.isUnsupported -> onTrouble(RoomTrouble.UNSUPPORTED)
            known.isUnknown -> onTrouble(RoomTrouble.UNKNOWN)
            else -> try {
                when (api.requestInstall(activity, !asked)) {
                    ArCoreApk.InstallStatus.INSTALLED -> onReady()
                    else -> asked = true
                }
            } catch (_: UnavailableUserDeclinedInstallationException) {
                onTrouble(RoomTrouble.DECLINED)
            } catch (_: UnavailableDeviceNotCompatibleException) {
                onTrouble(RoomTrouble.UNSUPPORTED)
            } catch (e: Exception) {
                android.util.Log.w("RoomStage", "AR service", e)
                onTrouble(RoomTrouble.FAILED)
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Room(activity: Activity, ask: RoomAsk, onLost: () -> Unit, onTrouble: (RoomTrouble) -> Unit) {
    val file = ask.file
    var room by remember(file) { mutableStateOf<ArRoom?>(null) }
    var renderer by remember(file) { mutableStateOf<ModelRenderer?>(null) }
    var state by remember { mutableStateOf(RoomState.LOOKING) }
    var meters by remember { mutableFloatStateOf(0f) }
    var chrome by rememberSaveable { mutableStateOf(true) }
    var hint by remember { mutableStateOf(true) }
    val feet = remember { measuresInFeet() }
    // The doorway scene: what is being pointed out for it, the wall's end once known, and the doorway played.
    var pointing by remember { mutableStateOf<Pointing?>(null) }
    var edge by remember { mutableStateOf<FloatArray?>(null) }
    var missed by remember { mutableStateOf<Int?>(null) }
    var doorway by remember { mutableStateOf<Doorway?>(null) }

    AndroidView(
        factory = { ctx ->
            SurfaceView(ctx).also { surface ->
                try {
                    val opened = ArRoom(activity, { state = it }, { meters = it }, onLost)
                    room = opened
                    val r = ModelRenderer(ctx, surface, opened) { }
                    renderer = r
                    val glb = RandomAccessFile(file, "r").use { it.channel.map(FileChannel.MapMode.READ_ONLY, 0, it.length()) }
                    if (!r.load(glb)) error("${file.name} is not a model this phone reads")
                    r.setClay(ask.clay)
                } catch (t: Throwable) {
                    // A missing graphics feature or native library is an Error, not an Exception.
                    android.util.Log.w("RoomStage", "cannot open the room", t)
                    renderer?.destroy(); renderer = null
                    room?.close(); room = null
                    val why = if (t is UnavailableDeviceNotCompatibleException) RoomTrouble.UNSUPPORTED else if (t is UnavailableException) RoomTrouble.DECLINED else RoomTrouble.FAILED
                    surface.post { onTrouble(why) }
                }
            }
        },
        onRelease = { renderer?.destroy(); renderer = null; room?.close(); room = null },
        modifier = Modifier.fillMaxSize(),
    )
    val r = room ?: return
    LifecycleResumeEffect(r) {
        r.resume(); renderer?.draw()
        onPauseOrDispose { r.pause() }
    }
    LaunchedEffect(renderer, ask.move, doorway) { if (doorway == null) renderer?.play(ask.move) }
    LaunchedEffect(r, pointing != null) { r.seekWalls(pointing != null) }
    fun begin(d: Doorway) { pointing = null; edge = null; missed = null; doorway = d; r.play(d) }
    fun leaveDoorway() { pointing = null; edge = null; missed = null; doorway = null; r.endTake() }
    fun point(at: Offset) {
        val spot = r.floorAt(at.x, at.y)
        if (spot == null) { missed = R.string.ar_doorway_no_floor; return }
        missed = null
        val from = edge
        if (pointing == Pointing.EDGE || from == null) {
            val seen = r.doorwayAt(spot)
            if (seen != null) begin(seen) else { edge = spot; pointing = Pointing.WALL }
        } else {
            val shown = r.doorway(from, spot)
            if (shown != null) begin(shown) else missed = R.string.ar_doorway_too_near
        }
    }
    BackHandler(pointing != null || doorway != null) { leaveDoorway() }
    LaunchedEffect(state) { if (state == RoomState.STANDING) { delay(HINT_MS); hint = false } }
    // The viewer keeps the screen on. A phone laid down with the room open would keep its camera on too.
    val view = LocalView.current
    LaunchedEffect(state == RoomState.STANDING) {
        view.keepScreenOn = true
        if (state != RoomState.STANDING) { delay(LOOK_MS); view.keepScreenOn = false }
    }
    DisposableEffect(view) { onDispose { view.keepScreenOn = true } }

    Box(
        Modifier.fillMaxSize().testTag("room").pointerInput(r) {
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = false)
                var fingers = 1
                var moved = false
                var grabbed: FloatArray? = null
                while (true) {
                    val event = awaitPointerEvent()
                    val pressed = event.changes.filter { it.pressed }
                    if (pressed.isEmpty()) break
                    fingers = maxOf(fingers, pressed.size)
                    // In the scene the figure has its marks; a finger does not pull it off them.
                    if (doorway != null) moved = moved || (pressed.first().position - down.position).getDistance() > viewConfiguration.touchSlop
                    else if (pressed.size > 1) {
                        moved = true
                        r.placement.takeIf { it.placed }?.pinch(event.calculateZoom(), event.calculateRotation())
                    } else if (fingers == 1) {
                        val by: Offset = pressed.first().position - down.position
                        if (!moved && by.getDistance() > viewConfiguration.touchSlop) { moved = true; if (pointing == null) grabbed = r.foot() ?: floatArrayOf(down.position.x, down.position.y) }
                        // The foot moves as far as the finger did, wherever on the model the finger is.
                        grabbed?.let { r.drag(it[0] + by.x, it[1] + by.y) }
                    }
                    event.changes.forEach { it.consume() }
                }
                if (!moved && state == RoomState.STANDING) { if (pointing != null) point(down.position) else chrome = !chrome }
            }
        },
    )

    Box(Modifier.fillMaxSize()) {
        val standing = state == RoomState.STANDING
        edge?.let { Mark(r, it) }
        if (!standing) Row(Modifier.align(Alignment.BottomCenter).safeDrawingPadding().padding(24.dp)) { Pill(stringResource(state.says())) }
        pointing?.takeIf { standing }?.let { p ->
            Column(
                Modifier.align(Alignment.BottomCenter).safeDrawingPadding().padding(24.dp),
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Pill(stringResource(missed ?: p.text))
                TextButton(onClick = ::leaveDoorway, Modifier.clip(RoundedCornerShape(20.dp)).background(Color(0x99000000)).testTag("roomDoorwayCancel")) { Text(tr("common.cancel"), color = Color.White) }
            }
        }
        AnimatedVisibility(standing && chrome && pointing == null, Modifier.align(Alignment.BottomCenter), enter = fadeIn(), exit = fadeOut()) {
            Column(
                Modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xB3000000)))).safeDrawingPadding().padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                if (hint) Text(stringResource(R.string.ar_hint), color = Color.White, style = MaterialTheme.typography.bodySmall)
                if (ask.moves.isNotEmpty()) MovePicker(
                    ask.moves, if (doorway == null) ask.move else "", "roomMove",
                    extra = {
                        if (ask.moves.containsAll(DoorwayTake.NEEDS)) {
                            Switchable(stringResource(R.string.ar_doorway), doorway != null, "roomDoorway") { leaveDoorway(); pointing = Pointing.EDGE }
                            doorway?.let { d -> Switchable(stringResource(R.string.ar_doorway_again), false, "roomDoorwayAgain") { r.again() } }
                        }
                    },
                ) { leaveDoorway(); ask.pick(it) }
                val now = remember(meters) { r.placement.size() }
                // The scene is played life-size, beside a real door.
                if (doorway == null) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally)) {
                    Switchable(stringResource(R.string.ar_small), now == RoomPlacement.SMALL, "roomSmall") { r.placement.setSize(RoomPlacement.SMALL) }
                    Switchable(stringResource(R.string.ar_big), now == RoomPlacement.BIG, "roomBig") { r.placement.setSize(RoomPlacement.BIG) }
                }
                Text(stringResource(R.string.ar_tall, RoomPlacement.sizeText(meters, feet)), Modifier.testTag("roomSize"), color = Color.White, style = MaterialTheme.typography.labelMedium)
            }
        }
    }
}

/** What the person is asked to tap for the doorway scene. */
private enum class Pointing(@param:StringRes val text: Int) { EDGE(R.string.ar_doorway_edge), WALL(R.string.ar_doorway_wall) }

/** A ring on the spot that was tapped, which stays on it as the phone moves. */
@Composable
private fun Mark(room: ArRoom, spot: FloatArray) {
    var at by remember(spot) { mutableStateOf<Offset?>(null) }
    LaunchedEffect(room, spot) { while (true) withFrameNanos { at = room.onScreen(spot)?.let { Offset(it[0], it[1]) } } }
    Canvas(Modifier.fillMaxSize().testTag("roomMark")) {
        val c = at ?: return@Canvas
        drawCircle(Color(0x66000000), 13.dp.toPx(), c, style = Stroke(6.dp.toPx()))
        drawCircle(Color.White, 13.dp.toPx(), c, style = Stroke(3.dp.toPx()))
        drawCircle(Color.White, 3.dp.toPx(), c)
    }
}

@Composable
private fun Pill(text: String) = Text(
    text, Modifier.clip(RoundedCornerShape(20.dp)).background(Color(0x99000000)).padding(horizontal = 16.dp, vertical = 10.dp).testTag("roomSays"),
    color = Color.White, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyMedium,
)

@StringRes
private fun RoomState.says(): Int = when (this) {
    RoomState.TOO_DARK -> R.string.ar_dark
    RoomState.TOO_FAST -> R.string.ar_fast
    RoomState.TOO_PLAIN -> R.string.ar_plain
    RoomState.CAMERA_BUSY -> R.string.ar_camera_busy
    RoomState.LOOKING, RoomState.STANDING -> R.string.ar_look
}

private fun measuresInFeet(): Boolean =
    if (Build.VERSION.SDK_INT >= 28) android.icu.util.LocaleData.getMeasurementSystem(android.icu.util.ULocale.getDefault()) == android.icu.util.LocaleData.MeasurementSystem.US
    else Locale.getDefault().country in setOf("US", "LR", "MM")

private const val CHECK_MS = 10_000
private const val REFUSED_FOR_MS = 30L * 24 * 60 * 60 * 1000
private const val HINT_MS = 6_000L
private const val LOOK_MS = 120_000L
