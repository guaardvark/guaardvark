package com.guaardvark.mobile.ui.gallery

import android.content.Context
import android.content.Intent
import android.widget.Toast
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.PlayCircle
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.Fullscreen
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.HandOff
import com.guaardvark.mobile.data.SaveFolder
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.ui.library.rememberSaveWithPermission
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/*
 * One way to show and act on a picture, video or sound, wherever it appears (Chat, Home, Media):
 * the media itself, a tap that opens it over the whole screen, and the same row of actions under
 * it in the same order: Adjust, Retry, Save, Share, then anything only that place offers.
 */

/** One action under a media item: an icon with its word under it. */
data class MediaAction(val icon: ImageVector, val label: String, val tag: String, val onClick: () -> Unit)

/**
 * Starts the work again from a finished item. [kind] is "image", "video" or "audio"; with [start]
 * the create screen sends the prompt as soon as it has its choices (Retry), otherwise it opens
 * with the prompt in the box to change first (Adjust). [doc] is the item's Library document, when
 * it is one: a sound's screen reads its words and settings from it.
 */
fun interface Remake {
    fun open(kind: String, prompt: String, start: Boolean, doc: Int?)
}

/** Provided once at the app's root; null (no Adjust or Retry) in screens shown on their own, as in tests. */
val LocalRemake = staticCompositionLocalOf<Remake?> { null }

/** The icons under a media item, evenly spaced, each a 48 dp target. [onMedia] draws them light, over a dark player. */
@Composable
fun MediaActionBar(actions: List<MediaAction>, modifier: Modifier = Modifier, onMedia: Boolean = false) {
    if (actions.isEmpty()) return
    val tint = if (onMedia) Color.White else MaterialTheme.colorScheme.onSurfaceVariant
    Row(modifier.fillMaxWidth().testTag("mediaActions"), horizontalArrangement = Arrangement.SpaceEvenly) {
        actions.forEach { a ->
            Column(
                Modifier.weight(1f).heightIn(min = 48.dp).clip(RoundedCornerShape(10.dp))
                    .clickable(role = Role.Button, onClickLabel = a.label, onClick = a.onClick)
                    .padding(vertical = 6.dp).testTag(a.tag),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Icon(a.icon, null, Modifier.size(22.dp), tint = tint)
                Text(a.label, color = tint, style = MaterialTheme.typography.labelSmall, maxLines = 1, overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center)
            }
        }
    }
}

/**
 * Adjust, Retry, Save and Share for an item at [path] on the machine. Adjust and Retry need the
 * prompt it was made from; Retry is left out for a sound, whose kind (song, voice or effect) the
 * file does not say. Save and Share need the machine's client.
 */
@Composable
fun rememberMediaActions(kind: String, path: String?, name: String, prompt: String?, extra: List<MediaAction> = emptyList()): List<MediaAction> {
    val remake = LocalRemake.current
    val client = LocalMachineMedia.current.client
    val context = LocalContext.current
    val adjust = stringResource(R.string.media_adjust)
    val retry = tr("common.retry")
    val save = stringResource(R.string.media_save)
    val share = stringResource(R.string.share)
    val saveWithPermission = rememberSaveWithPermission<String> { p -> client?.let { MediaHandOff.save(context, it, p, name, kind) } }
    val p = prompt?.takeIf { it.isNotBlank() }
    return buildList {
        if (remake != null && p != null) {
            add(MediaAction(Icons.Outlined.Tune, adjust, "mediaAdjust") { MediaHandOff.withWholePrompt(client, path, p) { remake.open(kind, it, start = false, doc = documentIdOf(path)) } })
            if (kind != "audio") add(MediaAction(Icons.Outlined.Refresh, retry, "mediaRetry") { MediaHandOff.withWholePrompt(client, path, p) { remake.open(kind, it, start = true, doc = documentIdOf(path)) } })
        }
        if (path != null && client != null) {
            add(MediaAction(Icons.Outlined.Download, save, "mediaSave") { saveWithPermission(path) })
            add(MediaAction(Icons.Outlined.Share, share, "mediaShare") { MediaHandOff.share(context, client, path, name) })
        }
        addAll(extra)
    }
}

private val DOCUMENT_PATH = Regex("""(?:^|/)api/files/document/(\d+)(?:/|$)""")

/** The Library document a media path reads, in either form the app builds it; null for any other file. */
internal fun documentIdOf(path: String?): Int? = path?.let { DOCUMENT_PATH.find(it) }?.groupValues?.get(1)?.toIntOrNull()

/**
 * The prompt a Library file was made from, whole. A listing cuts it to 200 characters and marks the cut;
 * the file's recipe has all of it. [listed], without the mark, stands in when [path] is not a Library
 * file, the machine cannot be asked, or its recipe has no prompt.
 */
suspend fun wholePrompt(client: GxClient?, path: String?, listed: String): String {
    val shown = listed.removeSuffix("\u2026")
    val id = documentIdOf(path) ?: return shown
    client ?: return shown
    val recipe = try {
        client.on(client.library, "/api/media/recipe/$id") { recipe(id) }["recipe"] as? kotlinx.serialization.json.JsonObject
    } catch (e: com.guaardvark.mobile.net.GxError) {
        null
    }
    return (recipe?.get("prompt") as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.content?.takeIf { it.isNotBlank() } ?: shown
}

/**
 * Save and Share for media that is not on the Media page's grid (a chat's video, a feed post): the
 * file is fetched on an app-wide scope, so leaving the screen does not stop it, and the phone says
 * when it is saved or why it could not be.
 */
object MediaHandOff {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** Runs [then] with the whole prompt of the file at [path], so a remake starts from all of it and not a list's short copy. */
    fun withWholePrompt(client: GxClient?, path: String?, listed: String, then: (String) -> Unit) {
        scope.launch { then(wholePrompt(client, path, listed)) }
    }

    fun save(context: Context, client: GxClient, path: String, name: String, kind: String) {
        val app = context.applicationContext
        scope.launch {
            val done = runCatching { saveToPhone(app, client, path, name, kind, null) }
            Toast.makeText(
                app,
                if (done.isSuccess) app.getString(R.string.saved_to, name, SaveFolder.forKind(kind).shown)
                else app.getString(R.string.media_handoff_failed, done.exceptionOrNull()?.message.orEmpty()),
                Toast.LENGTH_SHORT,
            ).show()
        }
    }

    fun share(context: Context, client: GxClient, path: String, name: String, text: String? = null) {
        val app = context.applicationContext
        scope.launch {
            runCatching { HandOff.fetch(app, client, path, name, null) }
                .onSuccess { uri ->
                    runCatching { app.startActivity(HandOff.shareIntent(uri, name, text).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                }
                .onFailure { Toast.makeText(app, app.getString(R.string.media_handoff_failed, it.message.orEmpty()), Toast.LENGTH_SHORT).show() }
        }
    }
}

/** A file name for a path on the machine: its last segment, without a query. */
fun nameOfPath(path: String): String = path.substringBefore('?').substringAfterLast('/').ifBlank { "media" }

/**
 * A video or sound inside a list (a chat reply, a feed post): a still or a waveform with a play mark,
 * the caption under it, and the action row. A tap plays it over the whole screen in the same player
 * as the Media page.
 */
@Composable
fun InlineMedia(kind: String, path: String, caption: String?, prompt: String?, modifier: Modifier = Modifier, poster: String? = null) {
    val media = LocalMachineMedia.current
    var playing by rememberSaveable(path) { mutableStateOf(false) }
    val name = nameOfPath(path)
    val actions = rememberMediaActions(kind, path, name, prompt, extra = listOf(
        MediaAction(Icons.Outlined.Fullscreen, stringResource(R.string.media_full_screen), "mediaOpen") { playing = true },
    ))
    val shape = RoundedCornerShape(14.dp)
    Column(modifier.fillMaxWidth().testTag("inlineMedia"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        if (kind == "audio") {
            Row(
                Modifier.fillMaxWidth().clip(shape).background(MaterialTheme.colorScheme.surfaceContainer)
                    .clickable(role = Role.Button, onClickLabel = stringResource(R.string.media_play)) { playing = true }.padding(14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Default.PlayCircle, null, Modifier.size(30.dp))
                Spacer(Modifier.width(10.dp))
                Icon(Icons.Outlined.GraphicEq, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.width(10.dp))
                Text(caption?.takeIf { it.isNotBlank() } ?: name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
            }
        } else {
            Box(
                Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(shape)
                    .border(0.5.dp, MaterialTheme.colorScheme.outlineVariant, shape).background(Color(0xFF0B0C0E))
                    .clickable(role = Role.Button, onClickLabel = stringResource(R.string.media_play)) { playing = true },
                contentAlignment = Alignment.Center,
            ) {
                if (poster != null && media.loader != null) {
                    coil3.compose.AsyncImage(
                        model = media.model(poster), contentDescription = null, imageLoader = media.loader,
                        contentScale = androidx.compose.ui.layout.ContentScale.Crop, modifier = Modifier.fillMaxSize(),
                    )
                }
                Icon(Icons.Default.PlayCircle, null, Modifier.size(52.dp), tint = Color.White)
            }
            caption?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis) }
        }
        MediaActionBar(actions)
    }
    if (playing) FullScreenPlayer(kind, path, caption ?: name, prompt) { playing = false }
}

/** The Media page's player over the whole screen for one file, with the same action row along the bottom. */
@Composable
fun FullScreenPlayer(kind: String, path: String, title: String, prompt: String?, onClose: () -> Unit) =
    FullScreenPager(listOf(KitItem(kind, path, title, prompt = prompt)), 0, onClose)

/** One file for the kit: its kind (image, video or audio), its path on the machine, a title, a still for lists, and its prompt. */
data class KitItem(val kind: String, val path: String, val title: String, val still: String? = null, val prompt: String? = null)

/**
 * Files over the whole screen, swiped between, each with the kit's action row. It opens over the
 * screen it was called from, so Back or Close returns there with nothing lost.
 */
@Composable
fun FullScreenPager(items: List<KitItem>, start: Int, onClose: () -> Unit) {
    if (items.isEmpty()) return
    val media = LocalMachineMedia.current
    var chrome by rememberSaveable { mutableStateOf(true) }
    var zoomed by remember { mutableStateOf(false) }
    var barPx by remember { mutableIntStateOf(0) }
    val density = LocalDensity.current
    val pager = rememberPagerState(initialPage = start.coerceIn(0, items.lastIndex)) { items.size }
    val current = items[pager.currentPage.coerceIn(0, items.lastIndex)]
    val actions = rememberMediaActions(current.kind, current.path, nameOfPath(current.path), current.prompt)
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black).testTag("fullScreenPlayer")) {
            HorizontalPager(pager, Modifier.fillMaxSize().testTag("fullScreenPager"), userScrollEnabled = !zoomed) { page ->
                val item = items[page]
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    val loader = media.loader
                    when {
                        item.kind == "image" && loader != null ->
                            ZoomableImage(media.model(item.path), item.title, loader, onTap = { chrome = !chrome }) { if (page == pager.currentPage) zoomed = it }
                        // A neighbour being swiped past shows its still; the player starts once the page settles.
                        media.client != null && page == pager.settledPage ->
                            MediaPlayer(
                                media, media.url(item.path), null, audio = item.kind == "audio", chrome = chrome, onChrome = { chrome = it },
                                controlsBottomPad = with(density) { barPx.toDp() } + 4.dp,
                            )
                        item.still != null && loader != null ->
                            coil3.compose.AsyncImage(
                                model = media.model(item.still), contentDescription = null, imageLoader = loader,
                                contentScale = androidx.compose.ui.layout.ContentScale.Fit, modifier = Modifier.fillMaxSize(),
                            )
                        else -> Icon(Icons.Default.PlayCircle, null, Modifier.size(64.dp), tint = Color.White)
                    }
                }
            }
            AnimatedVisibility(chrome, Modifier.align(Alignment.TopCenter), enter = fadeIn(), exit = fadeOut()) {
                Row(
                    Modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Color(0xB3000000), Color.Transparent)))
                        .safeDrawingPadding().padding(horizontal = 4.dp, vertical = 2.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = onClose) { Icon(Icons.Default.Close, tr("common.close"), tint = Color.White) }
                    Text(current.title, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                    if (items.size > 1) {
                        Text(
                            stringResource(R.string.media_page_of, pager.currentPage + 1, items.size), color = Color.White,
                            style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(horizontal = 12.dp).testTag("fullScreenPosition"),
                        )
                    }
                }
            }
            AnimatedVisibility(chrome || current.kind == "audio", Modifier.align(Alignment.BottomCenter), enter = fadeIn(), exit = fadeOut()) {
                MediaActionBar(
                    actions,
                    Modifier.background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xB3000000)))).safeDrawingPadding()
                        .onSizeChanged { barPx = it.height },
                    onMedia = true,
                )
            }
        }
    }
}

/**
 * Files shown inside a card or list, by one rule: a single file at the card's width with the action
 * row under it, several as a row of stills (with "N more" when [more] files exist beyond them). A
 * tap opens [FullScreenPager] over the current screen at that file.
 */
@Composable
fun MediaStrip(items: List<KitItem>, modifier: Modifier = Modifier, more: Int = 0, onMore: (() -> Unit)? = null) {
    if (items.isEmpty()) return
    val media = LocalMachineMedia.current
    var open by rememberSaveable { mutableStateOf<Int?>(null) }
    val one = items.singleOrNull()
    if (one != null && more == 0) {
        if (one.kind == "image") {
            Column(modifier.fillMaxWidth().testTag("mediaStrip"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                val loader = media.loader
                if (loader != null) {
                    coil3.compose.AsyncImage(
                        model = media.model(one.still ?: one.path), contentDescription = one.title, imageLoader = loader,
                        contentScale = androidx.compose.ui.layout.ContentScale.Fit,
                        modifier = Modifier.fillMaxWidth().heightIn(max = 360.dp).clip(RoundedCornerShape(14.dp))
                            .clickable(role = Role.Button, onClickLabel = stringResource(R.string.media_full_screen)) { open = 0 }
                            .testTag("mediaStripItem-0"),
                    )
                } else {
                    Text(one.title, style = MaterialTheme.typography.labelSmall)
                }
                MediaActionBar(rememberMediaActions("image", one.path, nameOfPath(one.path), one.prompt))
            }
        } else {
            InlineMedia(one.kind, one.path, one.title.ifBlank { null }, one.prompt, modifier.testTag("mediaStrip"), poster = one.still)
        }
    } else {
        Row(
            modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).testTag("mediaStrip"),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items.forEachIndexed { i, item ->
                Box(
                    Modifier.size(STRIP_THUMB).clip(RoundedCornerShape(10.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest)
                        .clickable(role = Role.Button, onClickLabel = stringResource(R.string.media_full_screen)) { open = i }
                        .semantics { contentDescription = item.title }.testTag("mediaStripItem-$i"),
                    contentAlignment = Alignment.Center,
                ) {
                    val loader = media.loader
                    if (item.still != null && loader != null) {
                        coil3.compose.AsyncImage(
                            model = media.model(item.still), contentDescription = null, imageLoader = loader,
                            contentScale = androidx.compose.ui.layout.ContentScale.Crop, modifier = Modifier.fillMaxSize(),
                        )
                    }
                    if (item.kind != "image") Icon(if (item.kind == "audio") Icons.Outlined.GraphicEq else Icons.Default.PlayCircle, null, Modifier.size(36.dp), tint = Color.White)
                }
            }
            if (more > 0) {
                Box(
                    Modifier.size(STRIP_THUMB).clip(RoundedCornerShape(10.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest)
                        .let { if (onMore != null) it.clickable(role = Role.Button, onClick = onMore) else it }.testTag("mediaStripMore"),
                    contentAlignment = Alignment.Center,
                ) { Text(tr("dashboard.approvals.more", "count" to more), style = MaterialTheme.typography.labelLarge, textAlign = TextAlign.Center) }
            }
        }
    }
    open?.let { i -> FullScreenPager(items, i) { open = null } }
}

private val STRIP_THUMB = 120.dp
