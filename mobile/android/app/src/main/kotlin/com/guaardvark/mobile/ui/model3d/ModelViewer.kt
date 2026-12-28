package com.guaardvark.mobile.ui.model3d

import android.view.SurfaceView
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.ViewInAr
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.input.pointer.util.VelocityTracker
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.SaveFolder
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.create.MovesOffer
import com.guaardvark.mobile.ui.create.Open3d
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import java.io.File
import java.io.RandomAccessFile
import java.nio.channels.FileChannel
import java.text.NumberFormat
import kotlinx.coroutines.delay

/** The viewer's own dark, the renderer's background seen through its tone curve. */
private val Backdrop = Color(0xFF1B1B1D)

data class ViewerActions(
    val close: () -> Unit = {}, val save: () -> Unit = {}, val share: () -> Unit = {}, val retry: () -> Unit = {},
    val addMoves: () -> Unit = {},
)

/**
 * What the buttons ask of the model on screen. [turn] counts presses, so Front pressed twice faces the front twice.
 * [above] and [below] are the shares of the height the buttons cover.
 */
data class StageState(val face: Float = 0f, val turn: Int = 0, val clay: Boolean = false, val turntable: Boolean = false, val move: String? = null, val above: Float = 0f, val below: Float = 0f) {
    companion object {
        /** Turning the phone keeps the clay, the turntable and the move; the model arrives anew. */
        val Saved = listSaver<StageState, Any>(
            { listOf(it.clay, it.turntable, it.move.orEmpty()) },
            { StageState(clay = it[0] as Boolean, turntable = it[1] as Boolean, move = (it[2] as String).ifEmpty { null }) },
        )
    }
}

/** What the room is opened with, and how it says which move was picked there. */
data class RoomAsk(val file: File, val clay: Boolean, val moves: List<String> = emptyList(), val move: String? = null, val pick: (String?) -> Unit = {})

/**
 * One 3D model, full screen: a finger turns it, two move and zoom, a tap clears everything else
 * off the screen. [stage] draws the model; a test or a preview passes its own.
 */
@Composable
fun ModelViewer(
    open: Open3d,
    title: String,
    actions: ViewerActions,
    stage: @Composable (File, StageState, () -> Unit, (Throwable) -> Unit, (Boolean) -> Unit) -> Unit = { f, s, ready, failed, tap -> FilamentStage(f, s, ready, failed, tap) },
) {
    Dialog(onDismissRequest = actions.close, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        ModelViewerContent(open, title, actions, stage = stage)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ModelViewerContent(
    open: Open3d,
    title: String,
    actions: ViewerActions,
    roomOffered: Boolean? = null,
    room: @Composable (RoomAsk, () -> Unit) -> Unit = { ask, leave -> RoomStage(ask, leave) },
    stage: @Composable (File, StageState, () -> Unit, (Throwable) -> Unit, (Boolean) -> Unit) -> Unit,
) {
    var chrome by rememberSaveable { mutableStateOf(true) }
    var ready by remember(open.file) { mutableStateOf(false) }
    var broken by remember(open.file) { mutableStateOf(false) }
    var hint by rememberSaveable { mutableStateOf(true) }
    var state by rememberSaveable(stateSaver = StageState.Saved) { mutableStateOf(StageState()) }

    val moves = open.playable
    // A figure that can move is not left standing like a doll; one that just learned to, walks.
    var greeted by rememberSaveable { mutableStateOf<String?>(null) }
    val greeting = "${open.model.stem} ${open.play}"
    if (open.play != null && greeted != greeting) { greeted = greeting; state = state.copy(move = open.play) }
    var inRoom by rememberSaveable { mutableStateOf(false) }
    val context = LocalContext.current
    // Read again on the way back: the room is where a phone turns out not to be supported.
    val offered = roomOffered ?: remember(inRoom) { ArSupport.offered(context) }

    val window = (LocalView.current.parent as? DialogWindowProvider)?.window
    DisposableEffect(window, chrome) {
        window?.let { WindowCompat.getInsetsController(it, it.decorView) }?.apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            isAppearanceLightStatusBars = false
            if (chrome) show(WindowInsetsCompat.Type.systemBars()) else hide(WindowInsetsCompat.Type.systemBars())
        }
        onDispose { }
    }
    // The phone stays awake while a model is up: a turntable needs no touch.
    val view = LocalView.current
    DisposableEffect(view) { view.keepScreenOn = true; onDispose { view.keepScreenOn = false } }
    LaunchedEffect(ready) { if (ready) { delay(HINT_MS); hint = false } }

    // One renderer at a time: the room takes the plain viewer's place and gives it back.
    if (inRoom) open.file?.let { f ->
        room(RoomAsk(f, state.clay, moves, state.move) { state = state.copy(move = it) }) { inRoom = false; ready = false; chrome = true }
        return
    }

    var tall by remember { mutableIntStateOf(1) }
    var top by remember { mutableIntStateOf(0) }
    var bottom by remember { mutableIntStateOf(0) }
    val covered = if (chrome && ready) state.copy(above = top.toFloat() / tall, below = bottom.toFloat() / tall) else state
    Box(Modifier.fillMaxSize().background(Backdrop).onSizeChanged { tall = it.height.coerceAtLeast(1) }.testTag("modelViewer")) {
        open.file?.takeIf { !broken }?.let { f -> stage(f, covered, { ready = true }, { broken = true }, { twice ->
            chrome = !chrome
            if (twice) state = state.copy(face = 0f, turn = state.turn + 1, turntable = false)
        }) }

        if (!ready) Waiting(open, broken, actions, Modifier.align(Alignment.Center))

        AnimatedVisibility(chrome, Modifier.align(Alignment.TopCenter).onSizeChanged { if (chrome) top = it.height }, enter = fadeIn(), exit = fadeOut()) {
            Row(
                Modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Color(0xB3000000), Color.Transparent))).safeDrawingPadding().padding(4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = actions.close, Modifier.testTag("modelClose")) { Icon(Icons.Outlined.Close, tr("common.close"), tint = Color.White) }
                Text(title, Modifier.weight(1f), color = Color.White, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (open.busy) CircularProgressIndicator(Modifier.padding(12.dp).size(20.dp), color = Color.White, strokeWidth = 2.dp)
                else {
                    IconButton(onClick = actions.save, Modifier.testTag("modelSave")) { Icon(Icons.Outlined.Download, stringResource(R.string.save_to_phone), tint = Color.White) }
                    IconButton(onClick = actions.share, Modifier.testTag("modelShare")) { Icon(Icons.Outlined.Share, stringResource(R.string.share), tint = Color.White) }
                }
            }
        }
        val note = open.error != null && ready || open.phoneFull && open.file != null || open.saved
        AnimatedVisibility(chrome && (ready || note), Modifier.align(Alignment.BottomCenter).onSizeChanged { if (chrome) bottom = it.height }, enter = fadeIn(), exit = fadeOut()) {
            Column(
                Modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xB3000000)))).safeDrawingPadding().padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                when {
                    open.error != null -> Note(errorText(open.error))
                    open.phoneFull -> Note(stringResource(R.string.model3d_phone_full))
                    open.saved -> Note(stringResource(R.string.saved_to, open.model.savedName, SaveFolder.DOWNLOADS.shown))
                    hint -> Note(stringResource(R.string.model3d_hint))
                    !open.textured -> Note(stringResource(R.string.model3d_lighter))
                }
                if (ready) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally)) {
                    Side(tr("imageTo3d.front"), "modelFront") { state = state.copy(face = 0f, turn = state.turn + 1, turntable = false) }
                    Side(tr("imageTo3d.side"), "modelSide") { state = state.copy(face = -90f, turn = state.turn + 1, turntable = false) }
                    Side(tr("imageTo3d.back"), "modelBack") { state = state.copy(face = 180f, turn = state.turn + 1, turntable = false) }
                    Switchable(tr("imageTo3d.turntable"), state.turntable, "modelTurntable") { state = state.copy(turntable = !state.turntable) }
                    // The lighter file's colors sit in the mesh itself and would tint the clay.
                    if (open.textured) Switchable(tr("imageTo3d.clay"), state.clay, "modelClay") { state = state.copy(clay = !state.clay) }
                }
                if (ready) {
                    if (moves.isNotEmpty()) MovePicker(moves, state.move, "modelMove") { state = state.copy(move = it) }
                    else open.offer?.let { AddMoves(it, actions.addMoves) }
                }
                if (ready && offered) FilledTonalButton(onClick = { inRoom = true }, Modifier.testTag("modelRoom")) {
                    Icon(Icons.Outlined.ViewInAr, null, Modifier.size(18.dp))
                    Text(stringResource(R.string.ar_open), Modifier.padding(start = 8.dp))
                }
                open.model.triangles?.let {
                    Text(stringResource(R.string.model3d_triangles, NumberFormat.getIntegerInstance().format(it)), color = Color(0xB3FFFFFF), style = MaterialTheme.typography.labelSmall)
                }
            }
        }
    }
}

/** What the figure does, one press each, with standing still first. */
@Composable
internal fun MovePicker(moves: List<String>, now: String?, tag: String, extra: @Composable () -> Unit = {}, pick: (String?) -> Unit) =
    Row(
        Modifier.horizontalScroll(rememberScrollState()).testTag(tag),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) {
        extra()
        Switchable(tr("imageTo3d.moveNone"), now == null, "$tag-none") { pick(null) }
        moves.forEach { m -> Switchable(moveName(m), now == m, "$tag-$m") { pick(m) } }
    }

/** A move a newer machine added has no translation here yet and goes by its own name. */
@Composable
private fun moveName(move: String): String = tr("imageTo3d.moves.$move").takeUnless { it.endsWith("moves.$move") } ?: move

/** The button that has the machine give this figure moves, and how far that is. */
@Composable
private fun AddMoves(offer: MovesOffer, onAdd: () -> Unit) {
    val run = offer.run
    if (run != null && run.error == null && run.refused == null) {
        var now by remember { mutableLongStateOf(android.os.SystemClock.elapsedRealtime()) }
        LaunchedEffect(run.startedAt) { while (true) { now = android.os.SystemClock.elapsedRealtime(); delay(500) } }
        Row(Modifier.testTag("modelMovesRun"), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            val part = run.installed
            if (part != null && part > 0f) CircularProgressIndicator(progress = { part }, Modifier.size(18.dp), color = Color.White, strokeWidth = 2.dp)
            else CircularProgressIndicator(Modifier.size(18.dp), color = Color.White, strokeWidth = 2.dp)
            Note(
                run.away?.let { errorText(it) } ?: when {
                    run.installed != null -> tr("imageTo3d.movesInstalling")
                    run.startedAt == null -> tr("imageTo3d.queued")
                    else -> tr("imageTo3d.movesRunning", "s" to ((now - run.startedAt) / 1000).coerceAtLeast(0))
                },
            )
        }
        return
    }
    if (run != null) Note(run.refused?.let { errorText(it) } ?: run.error.orEmpty().ifBlank { tr("imageTo3d.movesFailed") })
    OutlinedButton(onClick = onAdd, Modifier.testTag("modelAddMoves")) {
        Text(if (offer.installGb == null) tr("imageTo3d.addMoves") else tr("imageTo3d.addMovesInstall", "gb" to offer.installGb), color = Color.White)
    }
    if (run == null) Text(tr("imageTo3d.addMovesHelp"), Modifier.widthIn(max = 420.dp), color = Color(0xB3FFFFFF), style = MaterialTheme.typography.labelSmall, textAlign = TextAlign.Center)
}

@Composable
private fun Note(text: String) = Text(text, Modifier.testTag("modelNote"), color = Color.White, style = MaterialTheme.typography.bodySmall, textAlign = TextAlign.Center)

@Composable
private fun chipColors() = FilterChipDefaults.filterChipColors(labelColor = Color.White, containerColor = Color(0x33FFFFFF))

@Composable
private fun Side(label: String, tag: String, onClick: () -> Unit) =
    FilterChip(false, onClick, { Text(label) }, Modifier.testTag(tag), colors = chipColors(), border = null)

@Composable
internal fun Switchable(label: String, on: Boolean, tag: String, onClick: () -> Unit) =
    FilterChip(on, onClick, { Text(label) }, Modifier.testTag(tag), colors = chipColors(), border = null)

/** The model's picture while its file comes down and is read, or why neither happened. */
@Composable
private fun Waiting(open: Open3d, broken: Boolean, actions: ViewerActions, modifier: Modifier) {
    val media = LocalMachineMedia.current
    Column(modifier.padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
        if (open.error != null || broken || open.phoneFull) {
            Text(
                open.error?.let { errorText(it) } ?: stringResource(if (broken) R.string.model3d_cannot_draw else R.string.model3d_phone_full),
                Modifier.widthIn(max = 360.dp).testTag("modelFailed"), color = Color.White,
            )
            if (!broken) OutlinedButton(onClick = actions.retry) { Text(tr("common.retry"), color = Color.White) }
            return@Column
        }
        open.model.still?.let { p ->
            media.loader?.let { AsyncImage(media.model(p), null, it, Modifier.size(260.dp).alpha(0.55f), contentScale = ContentScale.Fit) }
        }
        val total = open.total
        if (open.file == null && total != null && total > 0) {
            CircularProgressIndicator(progress = { (open.done.toFloat() / total).coerceIn(0f, 1f) }, color = Color.White)
            Text("${open.done / MB} / ${total / MB} MB", color = Color.White, style = MaterialTheme.typography.labelMedium)
        } else {
            CircularProgressIndicator(color = Color.White)
        }
    }
}

/** The model itself, drawn by [ModelRenderer] on a surface behind the buttons. */
@Composable
private fun FilamentStage(file: File, state: StageState, onReady: () -> Unit, onFailed: (Throwable) -> Unit, onTap: (Boolean) -> Unit) {
    var renderer by remember(file) { mutableStateOf<ModelRenderer?>(null) }
    var wait by remember(file) { mutableStateOf(true) }
    val label = tr("imageTo3d.viewer")

    // One frame of the waiting picture first: opening the renderer holds the main thread a moment.
    LaunchedEffect(file) { delay(50); wait = false }
    LaunchedEffect(renderer, state.turn) { if (state.turn > 0) renderer?.let { it.orbit.face(state.face); it.draw() } }
    LaunchedEffect(renderer, state.turntable) { renderer?.let { it.orbit.turntable = state.turntable; it.draw() } }
    LaunchedEffect(renderer, state.above, state.below) { renderer?.let { it.orbit.cover(state.above, state.below); it.draw() } }
    LaunchedEffect(renderer, state.clay) { renderer?.setClay(state.clay) }
    LaunchedEffect(renderer, state.move) { renderer?.play(state.move) }

    if (!wait) {
        AndroidView(
            factory = { ctx ->
                SurfaceView(ctx).also { surface ->
                    try {
                        val r = ModelRenderer(ctx, surface, onReady = onReady)
                        renderer = r
                        val glb = RandomAccessFile(file, "r").use { it.channel.map(FileChannel.MapMode.READ_ONLY, 0, it.length()) }
                        if (!r.load(glb)) error("${file.name} is not a model this phone reads")
                    } catch (t: Throwable) {
                        // A missing graphics feature or native library is an Error, not an Exception.
                        android.util.Log.w("ModelViewer", "cannot draw ${file.name}", t)
                        renderer?.destroy()
                        renderer = null
                        surface.post { onFailed(t) }
                    }
                }
            },
            onRelease = { renderer?.destroy(); renderer = null },
            modifier = Modifier.fillMaxSize(),
        )
    }
    val r = renderer ?: return
    Box(
        Modifier.fillMaxSize().semantics { contentDescription = label }.testTag("modelStage").pointerInput(r) {
            var lastTap = 0L
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = false)
                r.orbit.hold(); r.orbit.held = true
                val speed = VelocityTracker().apply { addPosition(down.uptimeMillis, down.position) }
                var fingers = 1
                var moved = false
                var end = down.uptimeMillis
                while (true) {
                    val event = awaitPointerEvent()
                    val pressed = event.changes.filter { it.pressed }
                    end = event.changes.first().uptimeMillis
                    if (pressed.isEmpty()) break
                    fingers = maxOf(fingers, pressed.size)
                    if (pressed.size > 1) {
                        moved = true
                        val pan = event.calculatePan()
                        r.orbit.pinch(event.calculateZoom(), pan.x / size.height, pan.y / size.height)
                        r.draw()
                    } else if (fingers == 1) {
                        val c = pressed.first()
                        speed.addPosition(c.uptimeMillis, c.position)
                        if (!moved && (c.position - down.position).getDistance() > viewConfiguration.touchSlop) moved = true
                        if (moved) {
                            val d = c.positionChange()
                            r.orbit.turn(d.x / density, d.y / density)
                            r.draw()
                        }
                    }
                    event.changes.forEach { it.consume() }
                }
                r.orbit.held = false
                when {
                    moved && fingers == 1 -> r.orbit.flick(speed.calculateVelocity().x / density)
                    !moved && end - lastTap < viewConfiguration.doubleTapTimeoutMillis -> { lastTap = 0; onTap(true) }
                    !moved -> { lastTap = end; onTap(false) }
                }
                r.draw()
            }
        },
    )
}

private const val MB = 1024L * 1024L
private const val HINT_MS = 6_000L
