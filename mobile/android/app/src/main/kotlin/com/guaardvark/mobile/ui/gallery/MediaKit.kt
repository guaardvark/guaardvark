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
 * with the prompt in the box to change first (Adjust).
 */
fun interface Remake {
    fun open(kind: String, prompt: String, start: Boolean)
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
            add(MediaAction(Icons.Outlined.Tune, adjust, "mediaAdjust") { remake.open(kind, p, start = false) })
            if (kind != "audio") add(MediaAction(Icons.Outlined.Refresh, retry, "mediaRetry") { remake.open(kind, p, start = true) })
        }
        if (path != null && client != null) {
            add(MediaAction(Icons.Outlined.Download, save, "mediaSave") { saveWithPermission(path) })
            add(MediaAction(Icons.Outlined.Share, share, "mediaShare") { MediaHandOff.share(context, client, path, name) })
        }
        addAll(extra)
    }
}

/**
 * Save and Share for media that is not on the Media page's grid (a chat's video, a feed post): the
 * file is fetched on an app-wide scope, so leaving the screen does not stop it, and the phone says
 * when it is saved or why it could not be.
 */
object MediaHandOff {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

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
fun FullScreenPlayer(kind: String, path: String, title: String, prompt: String?, onClose: () -> Unit) {
    val media = LocalMachineMedia.current
    var chrome by rememberSaveable { mutableStateOf(true) }
    var barPx by remember { mutableIntStateOf(0) }
    val density = LocalDensity.current
    val actions = rememberMediaActions(kind, path, nameOfPath(path), prompt)
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black).testTag("fullScreenPlayer")) {
            if (media.client != null) {
                MediaPlayer(
                    media, media.url(path), null, audio = kind == "audio", chrome = chrome, onChrome = { chrome = it },
                    controlsBottomPad = with(density) { barPx.toDp() } + 4.dp,
                )
            }
            AnimatedVisibility(chrome, Modifier.align(Alignment.TopCenter), enter = fadeIn(), exit = fadeOut()) {
                Row(
                    Modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Color(0xB3000000), Color.Transparent)))
                        .safeDrawingPadding().padding(horizontal = 4.dp, vertical = 2.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = onClose) { Icon(Icons.Default.Close, tr("common.close"), tint = Color.White) }
                    Text(title, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                }
            }
            AnimatedVisibility(chrome || kind == "audio", Modifier.align(Alignment.BottomCenter), enter = fadeIn(), exit = fadeOut()) {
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
