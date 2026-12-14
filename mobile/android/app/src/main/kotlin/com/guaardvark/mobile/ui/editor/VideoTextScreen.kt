package com.guaardvark.mobile.ui.editor

import android.content.ActivityNotFoundException
import android.content.Context
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowForwardIos
import androidx.compose.material.icons.outlined.AutoFixHigh
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.TextFields
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.MediaRowDto
import com.guaardvark.mobile.net.OVERLAY_COLORS
import com.guaardvark.mobile.net.OVERLAY_MAX_TEXT
import com.guaardvark.mobile.net.OVERLAY_POSITIONS
import com.guaardvark.mobile.net.OverlayTextBody
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import com.guaardvark.mobile.ui.library.rememberSaveWithPermission
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

data class VideoTextState(
    val videos: List<MediaRowDto> = emptyList(),
    val loadingVideos: Boolean = false,
    /** The list failed: videoTextOverlay.loadFailed, as the page words it. */
    val loadFailed: Boolean = false,
    val selectedId: Int? = null,
    val text: String = "",
    val fontSize: Int = 48,
    val fontColor: String = "white",
    val position: String = "bottom-center",
    val border: Boolean = true,
    val boxBackground: Boolean = false,
    val rendering: Boolean = false,
    /** A key of the page's own messages (pickFirst, typeSomething) or the machine's words. */
    val errorKey: String? = null,
    val error: GxError? = null,
    val result: FileDto? = null,
) {
    val selected: MediaRowDto? get() = videos.firstOrNull { it.id == selectedId }
    val canRender: Boolean get() = !rendering && selectedId != null && text.isNotBlank()
}

/**
 * VideoTextOverlayPage.jsx on the phone: pick a video Document, type the text, pick its size,
 * color, one of nine positions, outline and background box, Render. The machine writes a new
 * video and leaves the original alone; the result plays, saves to the phone or shares.
 */
@HiltViewModel
class VideoTextViewModel @Inject constructor(
    @ApplicationContext context: Context,
    store: MachineStore,
    connections: Connections,
) : EditorViewModelBase(context, store, connections) {
    private val _state = MutableStateFlow(VideoTextState())
    val state: StateFlow<VideoTextState> = _state.asStateFlow()

    init { refresh() }

    fun refresh() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(loadingVideos = true) }
        try {
            val list = c.on(c.editor, "/api/video-overlay/videos") { videos() }.data?.videos.orEmpty()
            _state.update { it.copy(videos = list, loadingVideos = false, loadFailed = false) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            _state.update { it.copy(loadingVideos = false, loadFailed = true) }
        }
    }

    fun select(id: Int) = _state.update { it.copy(selectedId = id, result = null) }
    fun setText(t: String) = _state.update { it.copy(text = t.take(OVERLAY_MAX_TEXT)) }
    fun setFontSize(v: Int) = _state.update { it.copy(fontSize = v) }
    fun setColor(v: String) = _state.update { it.copy(fontColor = v) }
    fun setPosition(v: String) = _state.update { it.copy(position = v) }
    fun setBorder(v: Boolean) = _state.update { it.copy(border = v) }
    fun setBox(v: Boolean) = _state.update { it.copy(boxBackground = v) }
    fun clearError() = _state.update { it.copy(error = null, errorKey = null, loadFailed = false) }
    fun renderAgain() = _state.update { it.copy(result = null) }

    fun render() = viewModelScope.launch {
        val s = _state.value
        val id = s.selectedId ?: run { _state.update { it.copy(errorKey = "videoTextOverlay.pickFirst") }; return@launch }
        if (s.text.isBlank()) { _state.update { it.copy(errorKey = "videoTextOverlay.typeSomething") }; return@launch }
        if (s.rendering) return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(rendering = true, error = null, errorKey = null, result = null) }
        try {
            val body = OverlayTextBody(
                documentId = id, text = s.text.trim(), fontSize = s.fontSize, fontColor = s.fontColor,
                position = s.position, border = s.border, boxBackground = s.boxBackground,
            )
            val doc = c.on(c.editor, "/api/video-overlay/text") { overlayText(body) }.data
            _state.update { it.copy(rendering = false, result = doc) }
            if (doc == null) _state.update { it.copy(errorKey = "videoTextOverlay.renderFailed") }
            // The new video joins the list, so another overlay can go on top of it.
            refresh()
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            _state.update { it.copy(rendering = false, error = e) }
        }
    }
}

@Composable
fun VideoTextScreen(nav: EditorNav, vm: VideoTextViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val transfer by vm.transfer.collectAsStateWithLifecycle()
    val launch by vm.launch.collectAsStateWithLifecycle()
    val context = LocalContext.current
    LaunchedEffect(launch) {
        launch?.let { runCatching { context.startActivity(it) }.onFailure { e -> if (e !is ActivityNotFoundException) throw e }; vm.consumeLaunch() }
    }
    val save = rememberSaveWithPermission { f: PlayableFile -> vm.save(f) }
    // Read the state here, not only inside the provider's lambda, so this scope recomposes when the
    // first read lands and the media loader (the pictures) is made for the machine.
    val st = state
    val media = rememberMachineMedia(vm.machineId(), vm.clientNow())
    androidx.compose.runtime.CompositionLocalProvider(LocalMachineMedia provides media) {
        VideoTextContent(
            st, transfer, nav,
            VideoTextActions(
                refresh = { vm.refresh() }, select = vm::select, text = vm::setText, fontSize = vm::setFontSize, color = vm::setColor,
                position = vm::setPosition, border = vm::setBorder, box = vm::setBox, render = { vm.render() }, renderAgain = vm::renderAgain,
                clearError = vm::clearError, save = save, share = { vm.share(it) }, clearTransfer = vm::clearTransfer,
            ),
        )
    }
}

data class VideoTextActions(
    val refresh: () -> Unit = {},
    val select: (Int) -> Unit = {},
    val text: (String) -> Unit = {},
    val fontSize: (Int) -> Unit = {},
    val color: (String) -> Unit = {},
    val position: (String) -> Unit = {},
    val border: (Boolean) -> Unit = {},
    val box: (Boolean) -> Unit = {},
    val render: () -> Unit = {},
    val renderAgain: () -> Unit = {},
    val clearError: () -> Unit = {},
    val save: (PlayableFile) -> Unit = {},
    val share: (PlayableFile) -> Unit = {},
    val clearTransfer: () -> Unit = {},
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun VideoTextContent(state: VideoTextState, transfer: TransferNote, nav: EditorNav, actions: VideoTextActions) {
    var picking by rememberSaveable { mutableStateOf(false) }
    var playing by remember { mutableStateOf<PlayableFile?>(null) }
    val result = state.result?.let { r -> r.intId?.let { PlayableFile(it, r.filename, "video", r.updatedAt ?: r.uploadedAt) } }
    val source = state.selected?.let { PlayableFile(it.id, it.filename, "video", it.stamp) }

    Column(Modifier.fillMaxSize()) {
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Spacer(Modifier.size(4.dp))
            Text(tr("videoTextOverlay.subtitle"), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)

            // The preview: the result once rendered, else the source, else the hint.
            when {
                result != null -> {
                    SectionTitle(tr("videoTextOverlay.result"), Modifier.semantics { heading() })
                    Muted(result.filename)
                    PlayablePoster(result, { playing = result }, Modifier.testTag("videoTextResult"))
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(onClick = { actions.save(result) }) {
                            Icon(Icons.Outlined.Download, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(R.string.save_to_phone))
                        }
                        OutlinedButton(onClick = { actions.share(result) }) {
                            Icon(Icons.Outlined.Share, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(R.string.share))
                        }
                        TextButton(onClick = actions.renderAgain) { Text(tr("videoTextOverlay.renderAgain")) }
                    }
                }
                source != null -> {
                    SectionTitle(tr("videoTextOverlay.source"), Modifier.semantics { heading() })
                    PlayablePoster(source, { playing = source })
                    Muted(tr("videoTextOverlay.originalPreserved"))
                }
                else -> {
                    Box(
                        Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(12.dp))
                            .background(MaterialTheme.colorScheme.surfaceContainer).padding(20.dp),
                        contentAlignment = Alignment.Center,
                    ) { Muted(tr("videoTextOverlay.previewHint")) }
                }
            }
            if (transfer.busy) Row(verticalAlignment = Alignment.CenterVertically) { CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) }
            TransferLine(transfer, actions.clearTransfer, nav.addKey)

            SectionTitle(tr("videoTextOverlay.sourceVideo"), Modifier.semantics { heading() })
            SourcePickerRow(state, onClick = { picking = true })
            if (state.loadFailed) EditorErrorCard(null, tr("videoTextOverlay.loadFailed"), actions.clearError, nav.addKey)

            SectionTitle(tr("videoTextOverlay.text"), Modifier.semantics { heading() })
            OutlinedTextField(
                value = state.text, onValueChange = actions.text,
                modifier = Modifier.fillMaxWidth().testTag("videoTextInput"),
                placeholder = { Text(tr("videoTextOverlay.textPlaceholder")) },
                minLines = 2,
                supportingText = { Text("${state.text.length} / $OVERLAY_MAX_TEXT") },
            )

            SectionTitle(tr("videoTextOverlay.style"), Modifier.semantics { heading() })
            Text(tr("videoTextOverlay.fontSize", "size" to state.fontSize), style = MaterialTheme.typography.labelLarge)
            Slider(
                value = state.fontSize.toFloat(), onValueChange = { actions.fontSize((it / 2f).toInt() * 2) },
                valueRange = 16f..144f, steps = (144 - 16) / 2 - 1,
            )

            Text(tr("videoTextOverlay.color"), style = MaterialTheme.typography.labelLarge)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                OVERLAY_COLORS.forEach { (value, key, argb) ->
                    FilterChip(
                        selected = state.fontColor == value, onClick = { actions.color(value) },
                        label = { Text(tr("videoTextOverlay.colors.$key")) },
                        leadingIcon = {
                            Box(Modifier.size(16.dp).clip(RoundedCornerShape(4.dp)).background(Color(argb)).border(1.dp, MaterialTheme.colorScheme.outline, RoundedCornerShape(4.dp)))
                        },
                    )
                }
            }

            Text(tr("videoTextOverlay.position"), style = MaterialTheme.typography.labelLarge)
            PositionGrid(state.position, actions.position)

            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(tr("videoTextOverlay.outline"), Modifier.weight(1f))
                Switch(state.border, actions.border)
            }
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(tr("videoTextOverlay.backgroundBox"), Modifier.weight(1f))
                Switch(state.boxBackground, actions.box)
            }

            EditorErrorCard(state.error, state.errorKey?.let { tr(it) }, actions.clearError, nav.addKey)
            Spacer(Modifier.size(8.dp))
        }
        Surface(tonalElevation = 2.dp) {
            Button(
                onClick = actions.render, enabled = state.canRender,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp).heightIn(min = 52.dp).testTag("videoTextRender"),
            ) {
                if (state.rendering) {
                    CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                    Spacer(Modifier.width(10.dp))
                    Text(tr("videoTextOverlay.rendering"))
                } else {
                    Icon(Icons.Outlined.AutoFixHigh, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text(tr("videoTextOverlay.render"))
                }
            }
        }
    }

    if (picking) VideoPickerSheet(state, { picking = false }, actions)
    playing?.let { FullScreenPlayer(it, { playing = null }, actions.save, actions.share, nav.upscale) }
}

@Composable
private fun SourcePickerRow(state: VideoTextState, onClick: () -> Unit) {
    val sel = state.selected
    Card(Modifier.fillMaxWidth().clickable(enabled = !state.rendering, onClick = onClick).testTag("videoTextPick")) {
        Row(Modifier.padding(10.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            if (sel != null) EditorThumb(sel.id, "video", 48.dp, sel.thumbnailUrl)
            else Box(Modifier.size(48.dp).clip(RoundedCornerShape(6.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest), contentAlignment = Alignment.Center) {
                Icon(Icons.Outlined.TextFields, null, tint = MaterialTheme.colorScheme.primary)
            }
            Column(Modifier.weight(1f)) {
                Text(sel?.filename ?: tr("videoTextOverlay.pickVideo"), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge)
                sel?.size?.let { Muted(megabytes(it).orEmpty()) }
            }
            Icon(Icons.AutoMirrored.Outlined.ArrowForwardIos, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun VideoPickerSheet(state: VideoTextState, onDismiss: () -> Unit, actions: VideoTextActions) {
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(tr("videoTextOverlay.pickVideo"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            IconButton(onClick = actions.refresh) { Icon(Icons.Outlined.Refresh, tr("common.refresh")) }
        }
        when {
            state.videos.isEmpty() && state.loadingVideos -> Row(Modifier.fillMaxWidth().padding(24.dp), horizontalArrangement = Arrangement.Center) { CircularProgressIndicator() }
            state.videos.isEmpty() -> Muted(
                if (state.loadFailed) tr("videoTextOverlay.loadFailed") else tr("videoTextOverlay.noVideos"),
                Modifier.padding(24.dp),
            )
            else -> LazyColumn(Modifier.navigationBarsPadding(), contentPadding = PaddingValues(bottom = 16.dp)) {
                items(state.videos, key = { it.id }) { v ->
                    Row(
                        Modifier.fillMaxWidth().clickable { actions.select(v.id); onDismiss() }
                            .semantics { selected = v.id == state.selectedId }
                            .padding(horizontal = 16.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        EditorThumb(v.id, "video", 56.dp, v.thumbnailUrl)
                        Column(Modifier.weight(1f)) {
                            Text(v.filename, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium,
                                color = if (v.id == state.selectedId) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface)
                            megabytes(v.size)?.let { Muted(it) }
                        }
                    }
                    HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
                }
            }
        }
    }
}

/** The nine positions as the frame they land in: a tap on a cell picks it; its name shows under the grid. */
@Composable
private fun PositionGrid(value: String, onPick: (String) -> Unit) {
    val colors = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
        Column(
            Modifier.fillMaxWidth(0.7f).aspectRatio(16f / 9f).clip(RoundedCornerShape(10.dp))
                .background(colors.surfaceContainer).border(BorderStroke(1.dp, colors.outlineVariant), RoundedCornerShape(10.dp)),
        ) {
            OVERLAY_POSITIONS.chunked(3).forEach { row ->
                Row(Modifier.weight(1f).fillMaxWidth()) {
                    row.forEach { (pos, key) ->
                        val on = pos == value
                        val label = tr("videoTextOverlay.positions.$key")
                        Box(
                            Modifier.weight(1f).fillMaxSize().clickable { onPick(pos) }
                                .semantics { contentDescription = label; selected = on }.testTag("pos-$pos"),
                            contentAlignment = Alignment.Center,
                        ) {
                            Box(
                                Modifier.size(if (on) 18.dp else 10.dp).clip(CircleShape)
                                    .background(if (on) colors.primary else colors.outline.copy(alpha = 0.6f)),
                            )
                        }
                    }
                }
            }
        }
        Text(
            tr("videoTextOverlay.positions." + (OVERLAY_POSITIONS.firstOrNull { it.first == value }?.second ?: "bottomCenter")),
            Modifier.padding(top = 4.dp), style = MaterialTheme.typography.labelMedium, color = colors.primary,
        )
    }
}
