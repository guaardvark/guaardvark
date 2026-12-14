package com.guaardvark.mobile.ui.editor

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import coil3.compose.AsyncImage
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.HandOff
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SaveFolder
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GateDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.net.reasonKey
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.gallery.GalleryActions
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.MediaViewer
import com.guaardvark.mobile.ui.library.kindIcon
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive

/** Where the editor screens send a person: the web UI at a path, the machine's key, or Upscale with a file. */
data class EditorNav(val openWeb: (String) -> Unit = {}, val addKey: () -> Unit = {}, val upscale: (Int, String) -> Unit = { _, _ -> })

/** A machine file the screen can play, save or share; [stamp] versions the player's cache. */
data class PlayableFile(val documentId: Int, val filename: String, val kind: String, val stamp: String? = null)

/** What a save or share left to say: saved where, or why it failed. */
data class TransferNote(val savedName: String? = null, val savedFolder: String? = null, val error: GxError? = null, val busy: Boolean = false)

/** The selected machine's client, and saving or sharing one of its files, as the Media page does. */
abstract class EditorViewModelBase(
    protected val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private var machine: SavedMachine? = null

    private val _launch = MutableStateFlow<Intent?>(null)
    val launch: StateFlow<Intent?> = _launch.asStateFlow()
    private val _transfer = MutableStateFlow(TransferNote())
    val transfer: StateFlow<TransferNote> = _transfer.asStateFlow()

    protected suspend fun client(): GxClient? {
        val m = machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { machine = it } ?: return null
        return connections.client(m)
    }

    fun machineId(): String? = machine?.id

    fun clientNow(): GxClient? = machine?.let { connections.client(it) }

    fun consumeLaunch() { _launch.value = null }

    fun clearTransfer() { _transfer.value = TransferNote() }

    fun save(f: PlayableFile) = viewModelScope.launch {
        val c = client() ?: return@launch
        _transfer.value = TransferNote(busy = true)
        _transfer.value = try {
            saveToPhone(context, c, downloadPath(f.documentId), f.filename, f.kind, null)
            TransferNote(savedName = f.filename, savedFolder = SaveFolder.forKind(f.kind).shown)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            TransferNote(error = GxError.from(e))
        }
    }

    fun share(f: PlayableFile) = viewModelScope.launch {
        val c = client() ?: return@launch
        _transfer.value = TransferNote(busy = true)
        _transfer.value = try {
            _launch.value = HandOff.shareIntent(HandOff.fetch(context, c, downloadPath(f.documentId), f.filename, null), f.filename)
            TransferNote()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            TransferNote(error = GxError.from(e))
        }
    }
}

/** The thumbnail the editor's lists use (MediaThumb.jsx): a still for video and pictures, the kind's icon for sound. */
@Composable
fun EditorThumb(documentId: Int?, kind: String, size: Dp, thumbnailUrl: String? = null, modifier: Modifier = Modifier) {
    val media = LocalMachineMedia.current
    val src = thumbnailUrl ?: documentId?.takeIf { kind != "audio" }?.let { "api/files/thumbnail?document_id=$it" }
    var failed by remember(src) { mutableStateOf(false) }
    Box(
        modifier.size(size).clip(RoundedCornerShape(6.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest),
        contentAlignment = Alignment.Center,
    ) {
        val loader = media.loader
        if (src != null && loader != null && !failed) {
            AsyncImage(
                model = media.model(src), contentDescription = null, imageLoader = loader,
                contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize(), onError = { failed = true },
            )
        } else {
            Icon(kindIcon(kind), null, Modifier.size(size * 0.5f), tint = kindTint(kind))
        }
    }
}

/** MediaThumb.jsx's ICON_COLORS. */
@Composable
fun kindTint(kind: String): Color = when (kind) {
    "audio" -> Color(0xFF9C27B0)
    "image" -> MaterialTheme.colorScheme.tertiary
    else -> MaterialTheme.colorScheme.primary
}

/** A 16:9 still of [file] with a play mark; a tap opens it full screen. */
@Composable
fun PlayablePoster(file: PlayableFile, onPlay: () -> Unit, modifier: Modifier = Modifier) {
    val media = LocalMachineMedia.current
    Box(
        modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(12.dp)).background(Color.Black).clickable(onClick = onPlay),
        contentAlignment = Alignment.Center,
    ) {
        val loader = media.loader
        if (file.kind == "video" && loader != null) {
            AsyncImage(
                model = media.model("api/files/thumbnail?document_id=${file.documentId}&size=640&v=${file.stamp.orEmpty()}"),
                contentDescription = file.filename, imageLoader = loader, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize(),
            )
        } else {
            Icon(kindIcon(file.kind), null, Modifier.size(56.dp), tint = kindTint(file.kind))
        }
        Box(Modifier.size(56.dp).clip(CircleShape).background(Color(0x99000000)), contentAlignment = Alignment.Center) {
            Icon(Icons.Default.PlayArrow, tr("videoTextOverlay.preview"), Modifier.size(34.dp), tint = Color.White)
        }
    }
}

/** The Media page's full-screen viewer for one file: the player, rotate, save and share. */
@Composable
fun FullScreenPlayer(file: PlayableFile, onClose: () -> Unit, save: (PlayableFile) -> Unit, share: (PlayableFile) -> Unit, upscale: (Int, String) -> Unit) {
    val dto = remember(file) {
        FileDto(id = JsonPrimitive(file.documentId), filename = file.filename, media = file.kind, updatedAt = file.stamp)
    }
    MediaViewer(
        listOf(dto), dto,
        GalleryActions(view = { if (it == null) onClose() }, save = { save(file) }, share = { share(file) }, upscale = { onClose(); upscale(file.documentId, file.filename) }),
    )
}

/** GpuGateBanner.jsx (not queue mode): what holds the card, and that the buttons wait for it. */
@Composable
fun GpuGateBanner(gate: GateDto?, modifier: Modifier = Modifier) {
    val (key, args) = gate?.reasonKey() ?: return
    val reason = tr(key, *args.toList().toTypedArray())
    Card(modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
        Row(Modifier.padding(12.dp), horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.Info, null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.onSecondaryContainer)
            Text(tr("layoutCommon.gpuGate.blocked", "reason" to reason), color = MaterialTheme.colorScheme.onSecondaryContainer, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

/** A failure as a card: a refusal with the key's way out, else the backend's words, with a dismiss. */
@Composable
fun EditorErrorCard(error: GxError?, text: String?, onDismiss: () -> Unit, onAddKey: () -> Unit, modifier: Modifier = Modifier) {
    if (error is GxError.Refused) {
        RefusalNotice(error, onAddKey, modifier)
        return
    }
    val shown = text ?: error?.let { errorText(it) } ?: return
    Card(modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
        Row(Modifier.padding(start = 14.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(shown, Modifier.weight(1f), color = MaterialTheme.colorScheme.onErrorContainer, style = MaterialTheme.typography.bodyMedium)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

/** The quiet line a save or share leaves: where the file went, or the failure. */
@Composable
fun TransferLine(note: TransferNote, onDismiss: () -> Unit, onAddKey: () -> Unit) {
    note.error?.let { EditorErrorCard(it, null, onDismiss, onAddKey); return }
    val name = note.savedName ?: return
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(
            androidx.compose.ui.res.stringResource(com.guaardvark.mobile.R.string.saved_to, name, note.savedFolder.orEmpty()),
            Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
    }
}

/** "12.3 MB", as the Video Text page's list shows a file's size. */
fun megabytes(bytes: Long?): String? = bytes?.let { "%.1f MB".format(it / 1024.0 / 1024.0) }

@Composable
internal fun SectionTitle(text: String, modifier: Modifier = Modifier) {
    Text(text, modifier.padding(top = 6.dp), style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.onSurface)
}

@Composable
internal fun Muted(text: String, modifier: Modifier = Modifier) {
    Text(text, modifier, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

