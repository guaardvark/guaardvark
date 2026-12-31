package com.guaardvark.mobile.ui.gallery

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.res.Configuration
import androidx.annotation.OptIn
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.geometry.Offset
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.gestures.drag
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.VolumeOff
import androidx.compose.material.icons.automirrored.filled.VolumeUp
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Forward10
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Repeat
import androidx.compose.material.icons.filled.RepeatOne
import androidx.compose.material.icons.filled.Replay10
import androidx.compose.material.icons.filled.ScreenRotation
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material.icons.outlined.Movie
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material.icons.outlined.ZoomIn
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.net.kindOf
import com.guaardvark.mobile.net.thumbnailPath
import com.guaardvark.mobile.net.upscalable
import com.guaardvark.mobile.ui.common.edgeFade
import com.guaardvark.mobile.ui.common.findActivity
import com.guaardvark.mobile.ui.library.formatSize
import com.guaardvark.mobile.ui.library.kindIcon
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private val Scrim = Color(0xB3000000)
private const val SIDE_PANEL_DP = 320
private const val SEEK_MS = 10_000L
private val SPEEDS = listOf(1f, 1.5f, 2f, 0.5f)

/**
 * One item over the whole screen, upright or on its side, with a swipe to the ones beside it
 * in the grid. A tap hides and shows everything drawn over it. Pictures zoom (pinch or double
 * tap); videos and sounds play in [MediaPlayer]. The strip along the bottom is the grid in a
 * row; the details (what it was made from, its size, what can be done with it) sit under the
 * item when upright and beside it when the phone is on its side.
 */
@kotlin.OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun MediaViewer(items: List<FileDto>, f: FileDto, actions: GalleryActions) {
    val media = LocalMachineMedia.current
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val landscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    // An item opened from elsewhere (Home) may not be in the grid's rows yet: it shows alone.
    val pages = if (items.any { it.id == f.id }) items else listOf(f)
    val pager = rememberPagerState(initialPage = pages.indexOfFirst { it.id == f.id }.coerceAtLeast(0)) { pages.size }
    var zoomed by remember { mutableStateOf(false) }
    var chrome by rememberSaveable { mutableStateOf(true) }
    var details by rememberSaveable { mutableStateOf(true) }
    var shareMenu by remember { mutableStateOf(false) }
    // Height of what is drawn along the bottom, so the player's bar sits just above it.
    var bottomPx by remember { mutableIntStateOf(0) }
    val density = LocalDensity.current
    val activity = context.findActivity()
    // The phone's own rotation takes over again once the viewer is closed.
    val close = {
        activity?.requestedOrientation = android.content.pm.ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        actions.view(null)
    }
    LaunchedEffect(pager.settledPage, pages.size) {
        pages.getOrNull(pager.settledPage)?.let { if (it.id != f.id) actions.view(it) }
    }
    // Near the end of what is loaded, fetch the next page so the swipe does not stop.
    LaunchedEffect(pager.settledPage, pages.size) {
        if (pages === items && pager.settledPage >= pages.size - 4) actions.loadMore()
    }
    val kind = kindOf(f)
    // The list's prompt is a short copy; the details, Copy prompt and a remake use all of it once the machine has answered.
    val listed = f.prompt?.takeIf { it.isNotBlank() }
    var whole by remember(f.id) { mutableStateOf<String?>(null) }
    LaunchedEffect(f.id, listed) { whole = listed?.let { wholePrompt(media.client, f.intId?.let { id -> downloadPath(id) }, it) } }
    val prompt = whole ?: listed?.removeSuffix("\u2026")

    Dialog(
        onDismissRequest = close,
        properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false),
    ) {
        // The status and navigation bars go away with the rest when the item is alone on screen,
        // and whenever the phone is on its side.
        val dialogWindow = (LocalView.current.parent as? DialogWindowProvider)?.window
        DisposableEffect(dialogWindow, chrome, landscape) {
            val controller = dialogWindow?.let { WindowCompat.getInsetsController(it, it.decorView) }
            controller?.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            if (landscape || !chrome) controller?.hide(WindowInsetsCompat.Type.systemBars())
            else controller?.show(WindowInsetsCompat.Type.systemBars())
            onDispose { }
        }
        // Upright, the picture and its controls stay in the space above the strip, details and actions instead of under them.
        val clearOfPanel by androidx.compose.animation.core.animateDpAsState(if (chrome && !landscape) with(density) { bottomPx.toDp() } else 0.dp, label = "clearOfPanel")
        Box(Modifier.fillMaxSize().background(Color.Black).testTag("viewer")) {
            Row(Modifier.fillMaxSize()) {
                HorizontalPager(
                    pager, Modifier.weight(1f).fillMaxHeight().testTag("viewerPager"),
                    userScrollEnabled = !zoomed, key = { pages.getOrNull(it)?.id?.toString() ?: it },
                ) { page ->
                    val item = pages.getOrNull(page) ?: return@HorizontalPager
                    val itemKind = kindOf(item)
                    val id = item.intId
                    Box(Modifier.fillMaxSize().padding(bottom = clearOfPanel), contentAlignment = Alignment.Center) {
                        when {
                            id == null -> Icon(kindIcon(itemKind), null, Modifier.size(64.dp), tint = Color.White)
                            itemKind == "image" && media.loader != null ->
                                ZoomableImage(
                                    media.model(downloadPath(id)), item.title ?: item.filename, media.loader,
                                    onTap = { chrome = !chrome },
                                ) { if (page == pager.currentPage) zoomed = it }
                            (itemKind == "video" || itemKind == "audio") && media.client != null ->
                                // A neighbour being swiped past shows its still; the player starts once the page settles.
                                if (page == pager.settledPage) {
                                    MediaPlayer(
                                        media, media.url(downloadPath(id)), item.updatedAt ?: item.uploadedAt,
                                        audio = itemKind == "audio", chrome = chrome, onChrome = { chrome = it },
                                        // On its side the strip lies over the picture, so the controls sit above it.
                                        controlsBottomPad = if (landscape) with(density) { bottomPx.toDp() } + 4.dp else 4.dp,
                                    )
                                } else if (itemKind == "video" && media.loader != null) {
                                    AsyncImage(model = media.model(thumbnailPath(item, 640)), contentDescription = null, imageLoader = media.loader, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                                } else Icon(kindIcon(itemKind), null, Modifier.size(64.dp), tint = Color.White)
                            else -> Icon(kindIcon(itemKind), null, Modifier.size(64.dp), tint = Color.White)
                        }
                    }
                }
                if (landscape && chrome && details) {
                    DetailsPanel(f, prompt, Modifier.width(SIDE_PANEL_DP.dp).fillMaxHeight().background(Color(0xFF0B0C0E)).padding(top = 52.dp))
                }
            }

            AnimatedVisibility(chrome, Modifier.align(Alignment.TopCenter), enter = fadeIn(), exit = fadeOut()) {
                Row(
                    Modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Scrim, Color.Transparent)))
                        .safeDrawingPadding().padding(horizontal = 4.dp, vertical = 2.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = close) { Icon(Icons.Default.Close, tr("common.close"), tint = Color.White) }
                    Column(Modifier.weight(1f)) {
                        Text(f.title ?: f.filename, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
                        if (pages.size > 1) {
                            Text(
                                "${pager.currentPage + 1} / ${pages.size}${if (pages === items && actions.hasMore()) "+" else ""}",
                                Modifier.testTag("viewerPosition"), color = Color(0xFFB8C0C8), style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace,
                            )
                        }
                    }
                    IconButton(onClick = { details = !details }, modifier = Modifier.testTag("viewerDetails")) {
                        Icon(Icons.Outlined.Info, stringResource(R.string.media_details), tint = if (details) MaterialTheme.colorScheme.primary else Color.White)
                    }
                    IconButton(onClick = { activity?.let(::turn) }) {
                        Icon(Icons.Default.ScreenRotation, stringResource(R.string.media_rotate), tint = Color.White)
                    }
                }
            }

            AnimatedVisibility(chrome, Modifier.align(Alignment.BottomStart), enter = fadeIn(), exit = fadeOut()) {
                Column(
                    Modifier.then(if (landscape && details) Modifier.padding(end = SIDE_PANEL_DP.dp) else Modifier).fillMaxWidth()
                        .onSizeChanged { bottomPx = it.height }
                        .background(Brush.verticalGradient(listOf(Color.Transparent, Scrim))).safeDrawingPadding(),
                ) {
                    if (pages.size > 1) {
                        Filmstrip(pages, pager.currentPage) { scope.launch { pager.animateScrollToPage(it) } }
                    }
                    if (!landscape && details) {
                        DetailsPanel(f, prompt, Modifier.fillMaxWidth().heightIn(max = 150.dp))
                    }
                    Box {
                        MediaActionBar(viewerActions(f, kind, prompt, actions, close) { shareMenu = true }, onMedia = true)
                        DropdownMenu(shareMenu, { shareMenu = false }) {
                            DropdownMenuItem({ Text(stringResource(R.string.share)) }, { shareMenu = false; actions.share(f) }, leadingIcon = { Icon(Icons.Default.Share, null) }, modifier = Modifier.testTag("shareFile"))
                            DropdownMenuItem({ Text(stringResource(R.string.media_share_with_prompt)) }, { shareMenu = false; actions.shareWithPrompt(f) }, leadingIcon = { Icon(Icons.Default.Share, null) })
                            DropdownMenuItem({ Text(stringResource(R.string.media_copy_prompt)) }, { shareMenu = false; copyText(context, prompt.orEmpty()) }, leadingIcon = { Icon(Icons.Default.ContentCopy, null) })
                        }
                    }
                }
            }
        }
    }
}

/** Turns the screen onto its side, or upright again, whichever it is not now. */
private fun turn(activity: android.app.Activity) {
    val sideways = activity.resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
    activity.requestedOrientation =
        if (sideways) android.content.pm.ActivityInfo.SCREEN_ORIENTATION_USER_PORTRAIT
        else android.content.pm.ActivityInfo.SCREEN_ORIENTATION_USER_LANDSCAPE
}

private fun copyText(context: Context, text: String) {
    (context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager)?.setPrimaryClip(ClipData.newPlainText("prompt", text))
}

/** The grid as one row of small stills; the one on screen is outlined, and a tap goes to another. */
@Composable
private fun Filmstrip(pages: List<FileDto>, current: Int, onPick: (Int) -> Unit) {
    val media = LocalMachineMedia.current
    val row = rememberLazyListState()
    LaunchedEffect(current) { row.animateScrollToItem((current - 2).coerceAtLeast(0)) }
    LazyRow(
        Modifier.fillMaxWidth().edgeFade(row).testTag("viewerStrip"), state = row,
        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        itemsIndexed(pages, key = { _, p -> p.id.toString() }) { i, p ->
            val k = kindOf(p)
            val shape = RoundedCornerShape(8.dp)
            Box(
                Modifier.size(52.dp).clip(shape).background(Color(0xFF16181C))
                    .border(if (i == current) 2.dp else 0.5.dp, if (i == current) MaterialTheme.colorScheme.primary else Color(0x33FFFFFF), shape)
                    .clickable { onPick(i) },
                contentAlignment = Alignment.Center,
            ) {
                if ((k == "image" || k == "video") && media.loader != null) {
                    AsyncImage(model = media.model(thumbnailPath(p, 160)), contentDescription = p.title ?: p.filename, imageLoader = media.loader, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                } else Icon(kindIcon(k), null, Modifier.size(22.dp), tint = Color.White)
                if (k == "video") Icon(Icons.Default.PlayArrow, null, Modifier.size(18.dp), tint = Color.White)
            }
        }
    }
}

/**
 * The row of actions under the item, the same as under media in Chat and on Home: Adjust and
 * Retry (from its prompt), Save, Share (with its prompt when it has one), then what only the
 * Media page offers. Leaving for a create screen closes the viewer first.
 */
@Composable
private fun viewerActions(f: FileDto, kind: String, prompt: String?, actions: GalleryActions, close: () -> Unit, openShareMenu: () -> Unit): List<MediaAction> {
    val remake = LocalRemake.current
    val client = LocalMachineMedia.current.client
    val retry = tr("common.retry")
    return buildList {
        if (remake != null && prompt != null) {
            val path = f.intId?.let { downloadPath(it) }
            add(MediaAction(Icons.Outlined.Tune, stringResource(R.string.media_adjust), "viewerAdjust") { close(); MediaHandOff.withWholePrompt(client, path, prompt) { remake.open(kind, it, start = false, doc = f.intId) } })
            if (kind != "audio") add(MediaAction(Icons.Outlined.Refresh, retry, "viewerRetry") { close(); MediaHandOff.withWholePrompt(client, path, prompt) { remake.open(kind, it, start = true, doc = f.intId) } })
        }
        add(MediaAction(Icons.Default.Download, stringResource(R.string.media_save), "viewerSave") { actions.save(f) })
        add(MediaAction(Icons.Default.Share, stringResource(R.string.share), "viewerShare") { if (prompt == null) actions.share(f) else openShareMenu() })
        if (upscalable(f.filename)) add(MediaAction(Icons.Outlined.ZoomIn, stringResource(R.string.media_upscale), "viewerUpscale") { actions.upscale(f) })
        if (kind == "image") add(MediaAction(Icons.Outlined.Movie, stringResource(R.string.media_make_video), "viewerMakeVideo") { actions.makeVideo(f) })
    }
}

/** What the item was made from and its facts in one line of small type. */
@kotlin.OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DetailsPanel(f: FileDto, prompt: String?, modifier: Modifier) {
    Column(modifier.verticalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        prompt?.let { SelectionContainer { Text(it, color = Color.White, style = MaterialTheme.typography.bodyMedium) } }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            f.model?.let { Fact(it) }
            if (f.width != null && f.height != null) Fact("${f.width}×${f.height}")
            f.durationS?.let { Fact(clock((it * 1000).toLong())) }
            formatSize(f.size).takeIf { it.isNotEmpty() }?.let { Fact(it) }
            Fact(f.filename)
        }
    }
}

@Composable
private fun Fact(text: String) {
    Text(
        text, Modifier.clip(RoundedCornerShape(6.dp)).background(Color(0x1FFFFFFF)).padding(horizontal = 7.dp, vertical = 3.dp),
        color = Color(0xFFD5DBE1), style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, maxLines = 1, overflow = TextOverflow.Ellipsis,
    )
}

private fun clock(ms: Long): String {
    val t = (ms.coerceAtLeast(0) / 1000)
    return if (t >= 3600) "%d:%02d:%02d".format(t / 3600, t % 3600 / 60, t % 60) else "%d:%02d".format(t / 60, t % 60)
}

/**
 * Media3 playing [url] through the app-wide media cache over the machine's OkHttp client, with
 * this app's own controls: play and pause, ten seconds back and on (the buttons, or a double
 * tap on that half of the picture), a bar to drag through the file, speed, repeat and sound.
 * A tap shows and hides them with the rest of the viewer ([chrome]); while a video plays they
 * leave by themselves after a few seconds. Paused when the app leaves the foreground;
 * released with the viewer.
 */
@OptIn(UnstableApi::class)
@Composable
internal fun MediaPlayer(
    media: MachineMedia, url: String, version: String?, audio: Boolean,
    chrome: Boolean, onChrome: (Boolean) -> Unit, controlsBottomPad: androidx.compose.ui.unit.Dp,
) {
    val context = LocalContext.current
    val client = media.client ?: return
    val player = remember(url, version) {
        val source = if (media.caches != null && media.machineId != null) media.caches.mediaDataSource(media.machineId, client, version)
        else OkHttpDataSource.Factory(client.http)
        ExoPlayer.Builder(context).setMediaSourceFactory(DefaultMediaSourceFactory(source)).build().apply {
            setMediaItem(MediaItem.fromUri(url))
            prepare()
            playWhenReady = true
        }
    }
    // A file the phone cannot fetch or decode stops the player with an error; without this the
    // viewer would sit on a play button that does nothing.
    var failure by remember(player) { mutableStateOf<PlaybackException?>(null) }
    DisposableEffect(player) {
        val listener = object : Player.Listener {
            override fun onPlayerError(error: PlaybackException) { failure = error }
        }
        player.addListener(listener)
        onDispose { player.removeListener(listener) }
    }
    val owner = LocalLifecycleOwner.current
    DisposableEffect(player, owner) {
        val observer = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_STOP) player.pause() }
        owner.lifecycle.addObserver(observer)
        onDispose {
            owner.lifecycle.removeObserver(observer)
            player.release()
        }
    }
    var playing by remember(player) { mutableStateOf(true) }
    var buffering by remember(player) { mutableStateOf(true) }
    var position by remember(player) { mutableLongStateOf(0L) }
    var length by remember(player) { mutableLongStateOf(0L) }
    var dragging by remember(player) { mutableStateOf<Float?>(null) }
    var speed by rememberSaveable { mutableFloatStateOf(1f) }
    var repeat by rememberSaveable { mutableStateOf(false) }
    var muted by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(player, speed, repeat, muted) {
        player.playbackParameters = PlaybackParameters(speed)
        player.repeatMode = if (repeat) Player.REPEAT_MODE_ONE else Player.REPEAT_MODE_OFF
        player.volume = if (muted) 0f else 1f
    }
    LaunchedEffect(player) {
        while (true) {
            playing = player.isPlaying
            buffering = player.playbackState == Player.STATE_BUFFERING
            position = player.currentPosition
            length = player.duration.takeIf { it > 0 } ?: 0L
            delay(200)
        }
    }
    // A playing video is watched, not operated: the controls step aside until the next tap.
    LaunchedEffect(chrome, playing, dragging) {
        if (chrome && playing && !audio && dragging == null) {
            delay(3500)
            onChrome(false)
        }
    }
    fun seekBy(ms: Long) = player.seekTo((player.currentPosition + ms).coerceIn(0L, length.takeIf { it > 0 } ?: Long.MAX_VALUE))

    Box(
        Modifier.fillMaxSize().pointerInput(player) {
            detectTapGestures(
                onTap = { onChrome(!chrome) },
                onDoubleTap = { at -> seekBy(if (at.x < size.width / 2) -SEEK_MS else SEEK_MS) },
            )
        },
        contentAlignment = Alignment.Center,
    ) {
        if (audio) {
            Icon(Icons.Outlined.GraphicEq, null, Modifier.size(120.dp), tint = MaterialTheme.colorScheme.primary.copy(alpha = if (playing) 1f else 0.45f))
        } else {
            AndroidView(factory = { PlayerView(it).apply { useController = false; this.player = player } }, modifier = Modifier.fillMaxSize())
        }
        failure?.let { e ->
            Column(
                Modifier.padding(24.dp).clip(RoundedCornerShape(12.dp)).background(Color(0xCC000000)).padding(16.dp).testTag("playerError"),
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(stringResource(if (e.isLoadFailure()) R.string.media_load_failed else R.string.media_cant_play), color = Color.White, style = MaterialTheme.typography.bodyMedium)
                OutlinedButton(onClick = { failure = null; player.prepare(); player.play() }) { Text(stringResource(R.string.retry), color = Color.White) }
            }
        }
        if (buffering && failure == null) CircularProgressIndicator(color = Color.White)
        AnimatedVisibility((chrome || audio) && failure == null, enter = fadeIn(), exit = fadeOut()) {
            Box(Modifier.fillMaxSize()) {
                Row(Modifier.align(Alignment.Center), horizontalArrangement = Arrangement.spacedBy(22.dp), verticalAlignment = Alignment.CenterVertically) {
                    RoundControl(Icons.Default.Replay10, stringResource(R.string.media_back_10), 46) { seekBy(-SEEK_MS) }
                    RoundControl(
                        if (playing) Icons.Default.Pause else Icons.Default.PlayArrow,
                        stringResource(if (playing) R.string.media_pause else R.string.media_play), 64, tag = "playerPlayPause",
                    ) {
                        if (player.playbackState == Player.STATE_ENDED) player.seekTo(0)
                        if (player.isPlaying) player.pause() else player.play()
                    }
                    RoundControl(Icons.Default.Forward10, stringResource(R.string.media_forward_10), 46) { seekBy(SEEK_MS) }
                }
                Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().padding(start = 12.dp, end = 12.dp, bottom = controlsBottomPad)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(clock(dragging?.let { (it * length).toLong() } ?: position), color = Color.White, style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace)
                        Scrubber(
                            fraction = dragging ?: if (length > 0) (position.toFloat() / length).coerceIn(0f, 1f) else 0f,
                            enabled = length > 0,
                            onDrag = { dragging = it },
                            onRelease = { dragging?.let { player.seekTo((it * length).toLong()) }; dragging = null },
                            modifier = Modifier.weight(1f).padding(horizontal = 10.dp).testTag("playerSeek"),
                        )
                        Text(clock(length), color = Color.White, style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace)
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End), verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            (if (speed % 1f == 0f) "%.0f".format(speed) else "%.1f".format(speed)) + "×",
                            Modifier.clip(RoundedCornerShape(8.dp)).background(Color(0x33FFFFFF)).clickable(onClickLabel = stringResource(R.string.media_speed)) {
                                speed = SPEEDS[(SPEEDS.indexOf(speed) + 1).mod(SPEEDS.size)]
                            }.padding(horizontal = 10.dp, vertical = 6.dp).testTag("playerSpeed"),
                            color = Color.White, style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace,
                        )
                        IconButton(onClick = { repeat = !repeat }) {
                            Icon(if (repeat) Icons.Default.RepeatOne else Icons.Default.Repeat, stringResource(R.string.media_repeat), tint = if (repeat) MaterialTheme.colorScheme.primary else Color.White)
                        }
                        IconButton(onClick = { muted = !muted }) {
                            Icon(if (muted) Icons.AutoMirrored.Filled.VolumeOff else Icons.AutoMirrored.Filled.VolumeUp, stringResource(R.string.media_sound), tint = if (muted) MaterialTheme.colorScheme.primary else Color.White)
                        }
                    }
                }
            }
        }
    }
}

/** The file never reached the phone (network, the machine, a missing file), as opposed to arriving in a form the phone cannot decode. */
private fun PlaybackException.isLoadFailure(): Boolean = errorCode in 2000..2999

/** A thin line through the file with a dot at the place being played; a touch anywhere on it, or a drag, moves there. */
@Composable
private fun Scrubber(fraction: Float, enabled: Boolean, onDrag: (Float) -> Unit, onRelease: () -> Unit, modifier: Modifier) {
    val colors = com.guaardvark.mobile.ui.theme.GxAccent.colors()
    val label = stringResource(R.string.media_position)
    Canvas(
        modifier.height(32.dp)
            .semantics { contentDescription = label; progressBarRangeInfo = androidx.compose.ui.semantics.ProgressBarRangeInfo(fraction, 0f..1f) }
            .pointerInput(enabled) {
                if (!enabled) return@pointerInput
                awaitEachGesture {
                    val down = awaitFirstDown()
                    onDrag((down.position.x / size.width).coerceIn(0f, 1f))
                    drag(down.id) { change ->
                        onDrag((change.position.x / size.width).coerceIn(0f, 1f))
                        change.consume()
                    }
                    onRelease()
                }
            },
    ) {
        val y = size.height / 2
        val line = 3.dp.toPx()
        val at = size.width * fraction.coerceIn(0f, 1f)
        drawLine(Color(0x55FFFFFF), Offset(0f, y), Offset(size.width, y), line, StrokeCap.Round)
        if (at > 0f) drawLine(Brush.horizontalGradient(colors, endX = size.width), Offset(0f, y), Offset(at, y), line, StrokeCap.Round)
        drawCircle(Color.White, 6.dp.toPx(), Offset(at, y))
    }
}

@Composable
private fun RoundControl(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, sizeDp: Int, tag: String? = null, onClick: () -> Unit) {
    Box(
        Modifier.size(sizeDp.dp).clip(CircleShape).background(Color(0x73000000)).border(0.5.dp, Color(0x40FFFFFF), CircleShape)
            .clickable(onClickLabel = label, onClick = onClick).then(if (tag != null) Modifier.testTag(tag) else Modifier),
        contentAlignment = Alignment.Center,
    ) { Icon(icon, label, Modifier.size((sizeDp * 0.55f).dp), tint = Color.White) }
}
