package com.guaardvark.mobile.ui.editor

import android.content.ActivityNotFoundException
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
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
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.Undo
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.AutoFixHigh
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.DriveFileRenameOutline
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.FolderOpen
import androidx.compose.material.icons.outlined.GridView
import androidx.compose.material.icons.outlined.InsertDriveFile
import androidx.compose.material.icons.outlined.MovieFilter
import androidx.compose.material.icons.outlined.OpenInNew
import androidx.compose.material.icons.outlined.PlayArrow
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.RocketLaunch
import androidx.compose.material.icons.outlined.Save
import androidx.compose.material.icons.outlined.SaveAs
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.TextFields
import androidx.compose.material.icons.outlined.Upload
import androidx.compose.material.icons.outlined.ViewList
import androidx.compose.material.icons.outlined.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryTabRow
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.BinClip
import com.guaardvark.mobile.net.DirectorsNotes
import com.guaardvark.mobile.net.EditorProjectSummaryDto
import com.guaardvark.mobile.net.MediaRowDto
import com.guaardvark.mobile.net.PlanStatus
import com.guaardvark.mobile.net.SCAN_MODES
import com.guaardvark.mobile.net.TextElement
import com.guaardvark.mobile.net.editorFlag
import com.guaardvark.mobile.net.editorStr
import com.guaardvark.mobile.net.editorStrings
import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import com.guaardvark.mobile.ui.library.rememberSaveWithPermission
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

data class EditorActions(
    val new: () -> Unit = {},
    val openProjects: () -> Unit = {},
    val open: (String) -> Unit = {},
    val deleteProject: (String) -> Unit = {},
    val save: () -> Unit = {},
    val saveAs: (String) -> Unit = {},
    val rename: (String) -> Unit = {},
    val confirmDiscard: () -> Unit = {},
    val cancelDiscard: () -> Unit = {},
    val undo: () -> Unit = {},
    val reloadMedia: () -> Unit = {},
    val addMedia: (MediaRowDto, String) -> Unit = { _, _ -> },
    val upload: () -> Unit = {},
    val remove: (String) -> Unit = {},
    val setMaster: (String, Boolean) -> Unit = { _, _ -> },
    val setVolume: (String, Double) -> Unit = { _, _ -> },
    val scanMode: (String) -> Unit = {},
    val recipe: (String) -> Unit = {},
    val override: (String, String, kotlinx.serialization.json.JsonElement) -> Unit = { _, _, _ -> },
    val reanalyze: (String) -> Unit = {},
    val clipHash: (Int) -> Unit = {},
    val updateText: (String, Array<Pair<String, kotlinx.serialization.json.JsonElement>>) -> Unit = { _, _ -> },
    val deleteText: (String) -> Unit = {},
    val plan: () -> Unit = {},
    val render: () -> Unit = {},
    val quickRender: () -> Unit = {},
    val shotcut: () -> Unit = {},
    val clearError: () -> Unit = {},
    val retryLoad: () -> Unit = {},
    val saveFile: (PlayableFile) -> Unit = {},
    val shareFile: (PlayableFile) -> Unit = {},
    val clearTransfer: () -> Unit = {},
)

@Composable
fun VideoEditorScreen(nav: EditorNav, vm: VideoEditorViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val transfer by vm.transfer.collectAsStateWithLifecycle()
    val launch by vm.launch.collectAsStateWithLifecycle()
    val context = LocalContext.current
    LaunchedEffect(launch) {
        launch?.let { runCatching { context.startActivity(it) }.onFailure { e -> if (e !is ActivityNotFoundException) throw e }; vm.consumeLaunch() }
    }
    // The graphics card's state is read only while the screen is in front, as the page polls while open.
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setActive(true)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setActive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(true)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setActive(false) }
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris -> vm.upload(uris) }
    val saveFile = rememberSaveWithPermission { f: PlayableFile -> vm.save(f) }
    // Read the state here, not only inside the provider's lambda, so this scope recomposes when the
    // first read lands and the media loader (the pictures) is made for the machine.
    val st = state
    val media = rememberMachineMedia(vm.machineId(), vm.clientNow())
    androidx.compose.runtime.CompositionLocalProvider(LocalMachineMedia provides media) {
        VideoEditorContent(
            st, transfer, nav,
            EditorActions(
                new = vm::requestNew, openProjects = { vm.loadProjects() }, open = vm::requestOpen, deleteProject = { vm.deleteProject(it) },
                save = { vm.save() }, saveAs = { vm.saveAs(it) }, rename = { vm.rename(it) },
                confirmDiscard = vm::confirmDiscard, cancelDiscard = vm::cancelDiscard, undo = vm::undo,
                reloadMedia = { vm.loadMedia() }, addMedia = vm::addMedia, upload = { picker.launch(arrayOf("video/*", "audio/*", "image/*")) },
                remove = vm::removeClip, setMaster = vm::setMaster, setVolume = vm::setVolume, scanMode = vm::setScanMode, recipe = vm::setRecipe,
                override = vm::override, reanalyze = vm::reanalyze, clipHash = vm::loadClipHash,
                updateText = { id, p -> vm.updateText(id, *p) }, deleteText = vm::deleteText,
                plan = vm::plan, render = vm::render, quickRender = vm::quickRender, shotcut = { vm.openInShotcut() },
                clearError = vm::clearError, retryLoad = { vm.loadCurrent() },
                saveFile = saveFile, shareFile = { vm.share(it) }, clearTransfer = vm::clearTransfer,
            ),
        )
    }
}

private sealed interface EditorSheet {
    data object Library : EditorSheet
    data object Projects : EditorSheet
    data class Clip(val clipId: String) : EditorSheet
    data class Text(val id: String) : EditorSheet
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun VideoEditorContent(state: EditorUiState, transfer: TransferNote, nav: EditorNav, actions: EditorActions) {
    var sheet by remember { mutableStateOf<EditorSheet?>(null) }
    var nameDialog by rememberSaveable { mutableStateOf<String?>(null) }
    var playing by remember { mutableStateOf<PlayableFile?>(null) }

    if (!state.loaded) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
        return
    }
    if (state.meta == null) {
        Column(Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            EditorErrorCard(state.loadError, state.loadError?.let { tr("messages.videoEditor.loadCurrentProjectFailed") + ": " + errorText(it) }, actions.retryLoad, nav.addKey)
            OutlinedButton(onClick = actions.retryLoad) { Text(tr("common.retry")) }
            TextButton(onClick = { nav.openWeb("/video-editor") }) { Text(stringResource(R.string.open_in_web_ui)) }
        }
        return
    }

    Column(Modifier.fillMaxSize()) {
        ProjectBar(state, actions, onOpen = { sheet = EditorSheet.Projects; actions.openProjects() }, onName = { nameDialog = it })
        HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
        LazyColumn(
            Modifier.weight(1f).testTag("videoEditor"),
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item { PreviewSection(state, transfer, nav, actions) { playing = it } }
            item { PlanStatusSection(state) }
            item { GpuGateBanner(state.gate) }
            item { PlanButtons(state, actions) }
            item {
                val err = state.error
                val text = err?.machineText() ?: state.errorKey?.let { k -> tr(k) + (err?.let { ": " + errorText(it) } ?: "") }
                EditorErrorCard(err, text, actions.clearError, nav.addKey)
            }
            item { BinHeader(state, actions, onLibrary = { sheet = EditorSheet.Library }) }
            if (state.work.bin.isEmpty()) {
                item { EmptyBin() }
            } else {
                itemsIndexed(state.work.bin, key = { i, c -> "$i:${c.clipId}" }) { _, c -> BinRow(c, state, actions) { sheet = EditorSheet.Clip(c.clipId) } }
            }
            item { PlanSettings(state, actions) }
            if (state.work.textElements.isNotEmpty()) {
                item { SectionTitle(tr("videoEditor.options.textProperties"), Modifier.semantics { heading() }) }
                itemsIndexed(state.work.textElements, key = { i, t -> "text-$i:${t.id}" }) { _, t ->
                    Row(
                        Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable { sheet = EditorSheet.Text(t.id) }
                            .background(MaterialTheme.colorScheme.surfaceContainer).padding(12.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Icon(Icons.Outlined.TextFields, null, tint = MaterialTheme.colorScheme.primary)
                        Text(t.text.ifEmpty { "…" }, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
            item { ArrangementSection(state) }
            item {
                TextButton(onClick = { nav.openWeb("/video-editor") }) {
                    Icon(Icons.Outlined.OpenInNew, null, Modifier.size(16.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(R.string.open_in_web_ui))
                }
            }
        }
    }

    when (val s = sheet) {
        EditorSheet.Library -> LibrarySheet(state, actions) { sheet = null }
        EditorSheet.Projects -> ProjectsSheet(state, actions) { sheet = null }
        is EditorSheet.Clip -> {
            val c = state.work.bin.firstOrNull { it.clipId == s.clipId }
            if (c != null) ClipSheet(c, state, actions, onPlay = { f -> playing = f }) { sheet = null }
            else LaunchedEffect(s) { sheet = null }
        }
        is EditorSheet.Text -> {
            val t = state.work.textElements.firstOrNull { it.id == s.id }
            if (t != null) TextSheet(t, actions) { sheet = null } else LaunchedEffect(s) { sheet = null }
        }
        null -> Unit
    }
    nameDialog?.let { mode -> NameDialog(mode, state.meta.name, onDismiss = { nameDialog = null }) { name -> if (mode == "saveAs") actions.saveAs(name) else actions.rename(name); nameDialog = null } }
    state.confirmDiscard?.let {
        AlertDialog(
            onDismissRequest = actions.cancelDiscard,
            text = { Text(tr("videoEditor.page.discardConfirm")) },
            confirmButton = { TextButton(onClick = actions.confirmDiscard, modifier = Modifier.testTag("discardConfirm")) { Text(tr("common.ok")) } },
            dismissButton = { TextButton(onClick = actions.cancelDiscard) { Text(tr("common.cancel")) } },
        )
    }
    playing?.let { FullScreenPlayer(it, { playing = null }, actions.saveFile, actions.shareFile, nav.upscale) }
}

// ---- the project bar (ProjectBar.jsx) -------------------------------------------------------

@Composable
private fun ProjectBar(state: EditorUiState, actions: EditorActions, onOpen: () -> Unit, onName: (String) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val meta = state.meta ?: return
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 4.dp, top = 2.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        Box {
            TextButton(onClick = { menu = true }, modifier = Modifier.testTag("editorFile")) {
                Icon(Icons.Outlined.InsertDriveFile, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(tr("videoEditor.project.file"))
            }
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem({ Text(tr("videoEditor.project.new")) }, { menu = false; actions.new() }, leadingIcon = { Icon(Icons.Outlined.Add, null) })
                DropdownMenuItem({ Text(tr("videoEditor.project.open")) }, { menu = false; onOpen() }, leadingIcon = { Icon(Icons.Outlined.FolderOpen, null) })
                HorizontalDivider()
                DropdownMenuItem({ Text(tr("videoEditor.project.save")) }, { menu = false; actions.save() }, enabled = state.dirty, leadingIcon = { Icon(Icons.Outlined.Save, null) })
                DropdownMenuItem({ Text(tr("videoEditor.project.saveAsMenu")) }, { menu = false; onName("saveAs") }, leadingIcon = { Icon(Icons.Outlined.SaveAs, null) })
                DropdownMenuItem({ Text(tr("videoEditor.project.renameMenu")) }, { menu = false; onName("rename") }, leadingIcon = { Icon(Icons.Outlined.DriveFileRenameOutline, null) })
            }
        }
        Row(Modifier.weight(1f).clickable { onName("rename") }, verticalAlignment = Alignment.CenterVertically) {
            if (state.dirty) {
                Box(Modifier.padding(end = 6.dp).size(8.dp).clip(CircleShape).background(Color(0xFFFFA726)))
            }
            Column {
                Text(meta.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
                Text(
                    when { state.saving -> tr("videoEditor.project.saving"); state.dirty -> tr("videoEditor.project.unsaved"); else -> tr("videoEditor.project.saved") },
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        IconButton(onClick = actions.undo, enabled = state.undoDepth > 0) { Icon(Icons.AutoMirrored.Outlined.Undo, tr("layoutCommon.shortcuts.undo")) }
        IconButton(onClick = actions.save, enabled = state.dirty && !state.saving, modifier = Modifier.testTag("editorSave")) {
            Icon(Icons.Outlined.Save, tr("videoEditor.project.save"))
        }
    }
}

@Composable
private fun NameDialog(mode: String, current: String, onDismiss: () -> Unit, onSubmit: (String) -> Unit) {
    var name by rememberSaveable(mode) { mutableStateOf(if (mode == "rename") current else "$current copy") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(if (mode == "saveAs") tr("videoEditor.project.saveAsTitle") else tr("videoEditor.project.renameTitle")) },
        text = { OutlinedTextField(name, { name = it }, label = { Text(tr("videoEditor.project.name")) }, singleLine = true, modifier = Modifier.fillMaxWidth()) },
        confirmButton = {
            TextButton(onClick = { onSubmit(name.trim()) }, enabled = name.isNotBlank()) {
                Text(if (mode == "saveAs") tr("videoEditor.project.saveAs") else tr("videoEditor.project.rename"))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(tr("videoEditor.project.cancel")) } },
    )
}

// ---- preview and render result ---------------------------------------------------------

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PreviewSection(state: EditorUiState, transfer: TransferNote, nav: EditorNav, actions: EditorActions, onPlay: (PlayableFile) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        val preview = state.preview
        if (preview != null) {
            PlayablePoster(preview, { onPlay(preview) }, Modifier.testTag("editorPreview"))
            Muted(preview.filename, Modifier.fillMaxWidth())
        } else {
            Box(
                Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(12.dp)).background(Color.Black),
                contentAlignment = Alignment.Center,
            ) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Icon(Icons.Outlined.MovieFilter, null, Modifier.size(48.dp), tint = Color(0x80FFFFFF))
                    Text(tr("videoEditor.page.previewEmpty"), color = Color(0x80FFFFFF), style = MaterialTheme.typography.bodySmall)
                }
            }
        }
        val render = state.render
        if (render != null) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { actions.saveFile(render) }) {
                    Icon(Icons.Outlined.Download, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(R.string.save_to_phone))
                }
                OutlinedButton(onClick = { actions.shareFile(render) }) {
                    Icon(Icons.Outlined.Share, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(R.string.share))
                }
                if (state.mltPath != null) {
                    TextButton(onClick = actions.shotcut) {
                        Icon(Icons.Outlined.OpenInNew, null, Modifier.size(16.dp)); Spacer(Modifier.width(6.dp)); Text("Shotcut")
                    }
                }
            }
            if (state.mltPath != null) Muted(tr("videoEditor.page.shotcutTooltip"))
        } else if (state.mltPath != null) {
            TextButton(onClick = actions.shotcut) { Text("Shotcut") }
        }
        if (transfer.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        TransferLine(transfer, actions.clearTransfer, nav.addKey)
    }
}

// ---- plan status (PlanStatusPanel.jsx) ------------------------------------------------------

private fun statusKey(s: PlanStatus) = when (s) {
    PlanStatus.SUBMITTING -> "submitting"; PlanStatus.QUEUED -> "queued"; PlanStatus.RUNNING -> "running"
    PlanStatus.DONE -> "done"; PlanStatus.FAILED -> "failed"; PlanStatus.IDLE -> "idle"
}

private fun elapsed(ms: Long): String {
    if (ms <= 0) return "0s"
    val sec = ms / 1000
    val m = sec / 60
    return if (m > 0) "${m}m ${sec % 60}s" else "${sec % 60}s"
}

@Composable
private fun PlanStatusSection(state: EditorUiState) {
    val p = state.plan
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(p.status.active) {
        while (p.status.active) { now = System.currentTimeMillis(); delay(1000) }
    }
    val colors = MaterialTheme.colorScheme
    Column(verticalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.testTag("planStatus")) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp), itemVerticalAlignment = Alignment.CenterVertically) {
            val chipColor = when (p.status) {
                PlanStatus.DONE -> Color(0xFF2E7D32); PlanStatus.FAILED -> colors.error
                PlanStatus.IDLE -> colors.surfaceContainerHighest; else -> colors.primary
            }
            val onChip = if (p.status == PlanStatus.IDLE) colors.onSurface else Color.White
            Text(
                tr("videoEditor.plan.chip", "status" to tr("videoEditor.plan.status." + statusKey(p.status))),
                Modifier.clip(RoundedCornerShape(50)).background(chipColor).padding(horizontal = 10.dp, vertical = 3.dp),
                color = onChip, style = MaterialTheme.typography.labelMedium,
            )
            Muted(p.stageText ?: tr("videoEditor.plan.stage." + p.stageKey))
            p.startedAt?.let { Muted(elapsed((p.finishedAt ?: now) - it)) }
            p.jobId?.let { Text(it.take(8), style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, color = colors.onSurfaceVariant) }
        }
        if (p.status.active || p.status == PlanStatus.DONE) {
            val pct = if (p.status == PlanStatus.DONE) 100 else (p.progress * 100).toInt()
            LinearProgressIndicator(progress = { pct / 100f }, modifier = Modifier.fillMaxWidth())
            Muted("$pct%")
        }
        val work = state.work
        if (!work.canPlan && !p.status.active && state.planResult == null) {
            val key = when {
                work.videoClips.isEmpty() && work.masterSong == null -> "needClipsAndSong"
                work.videoClips.isEmpty() -> "needClip"
                else -> "needSong"
            }
            InfoLine(tr("videoEditor.plan.$key"), colors.secondaryContainer, colors.onSecondaryContainer)
        }
        (p.errorText ?: p.errorKey?.let { tr(it) })?.let { InfoLine(it, colors.errorContainer, colors.onErrorContainer) }
        val warnings = state.planResult?.warnings.orEmpty()
        if (warnings.isNotEmpty()) InfoLine(warnings.take(3).joinToString("\n"), Color(0x33FFA726), colors.onSurface)
    }
}

@Composable
private fun InfoLine(text: String, bg: Color, fg: Color) {
    Text(text, Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(bg).padding(horizontal = 12.dp, vertical = 8.dp), color = fg, style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun PlanButtons(state: EditorUiState, actions: EditorActions) {
    val p = state.plan
    val planningLabel = tr("videoEditor.page.planning", "percent" to (p.progress * 100).toInt())
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = actions.plan, enabled = state.canPlan, modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("editorPlan")) {
                if (p.status.active) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(18.dp))
                Spacer(Modifier.width(6.dp))
                Text(if (p.status.active && !state.quickPending) planningLabel else tr("videoEditor.page.plan"), maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Button(
                onClick = actions.render,
                enabled = state.planResult != null && !state.rendering && !state.quickPending && !state.gpuBusy,
                modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("editorRender"),
            ) {
                if (state.rendering) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                else Icon(Icons.Outlined.AutoFixHigh, null, Modifier.size(18.dp))
                Spacer(Modifier.width(6.dp))
                Text(if (state.rendering) tr("videoEditor.page.rendering") else tr("videoEditor.page.render"), maxLines = 1)
            }
        }
        FilledTonalButton(
            onClick = actions.quickRender,
            enabled = state.canPlan && !state.rendering && !state.quickPending && !state.gpuBusy,
            modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag("editorQuickRender"),
        ) {
            if ((p.status.active || state.rendering) && state.quickPending) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            else Icon(Icons.Outlined.RocketLaunch, null, Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
            Text(
                if (state.quickPending) (if (state.rendering) tr("videoEditor.page.rendering") else planningLabel) else tr("videoEditor.page.quickRender"),
                maxLines = 1,
            )
        }
        Muted(if (state.planResult == null) tr("videoEditor.page.planFirst") + " · " + tr("videoEditor.page.quickRenderTooltip") else tr("videoEditor.page.renderTooltip"))
    }
}

// ---- the bin (BinPanel.jsx, BinClipTile.jsx) --------------------------------------------

@Composable
private fun BinHeader(state: EditorUiState, actions: EditorActions, onLibrary: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(tr("videoEditor.bin.title"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            Muted(tr("videoEditor.bin.clipCount", "count" to state.work.bin.size))
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilledTonalButton(onClick = onLibrary, modifier = Modifier.weight(1f).testTag("editorLibrary")) {
                Icon(Icons.Outlined.Add, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(tr("videoEditor.cards.media"), maxLines = 1)
            }
            OutlinedButton(onClick = actions.upload, enabled = state.uploading == null, modifier = Modifier.weight(1f).testTag("editorUpload")) {
                Icon(Icons.Outlined.Upload, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(stringResource(R.string.editor_upload), maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        state.uploading?.let {
            Muted(tr("videoEditor.bin.uploading"))
            LinearProgressIndicator(progress = { it }, modifier = Modifier.fillMaxWidth())
        }
    }
}

@Composable
private fun EmptyBin() {
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).border(1.dp, MaterialTheme.colorScheme.outlineVariant, RoundedCornerShape(12.dp)).padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(Icons.Outlined.FolderOpen, null, Modifier.size(40.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f))
        Muted(tr("videoEditor.bin.empty"))
    }
}

@Composable
private fun BinRow(c: BinClip, state: EditorUiState, actions: EditorActions, onOpen: () -> Unit) {
    val warning = state.planResult?.warningFor(c.filename)
    val kept = state.planResult?.keptRanges(c.clipId)
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(MaterialTheme.colorScheme.surfaceContainer)
            .clickable(onClick = onOpen).padding(8.dp).testTag("bin-${c.clipId}"),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        EditorThumb(c.documentId, c.kind, 48.dp)
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (c.isMasterSong) Icon(Icons.Filled.Star, tr("videoEditor.bin.masterSoundtrack"), Modifier.size(16.dp), tint = Color(0xFFFFA726))
                Text(c.filename, Modifier.weight(1f, fill = false), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                if (warning != null) Icon(Icons.Outlined.WarningAmber, warning, Modifier.size(16.dp).padding(start = 2.dp), tint = Color(0xFFFFA726))
            }
            KeptRangesStrip(kept?.first ?: c.keptRanges, kept?.second ?: c.durationSeconds)
            warning?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis) }
        }
        IconButton(onClick = { actions.remove(c.clipId) }) { Icon(Icons.Outlined.Close, tr("videoEditor.bin.remove"), Modifier.size(18.dp)) }
    }
}

/** BinClipTile.jsx:KeptRangesStrip: kept stretches in green, cut ones dimmed red. */
@Composable
private fun KeptRangesStrip(ranges: List<Pair<Double, Double>>?, duration: Double?) {
    if (ranges.isNullOrEmpty() || duration == null || duration <= 0) return
    val kept = Color(0xFF43A047)
    val cut = Color(0x59B71C1C)
    Canvas(Modifier.fillMaxWidth().padding(top = 4.dp).height(4.dp).clip(RoundedCornerShape(2.dp))) {
        drawRect(cut, size = size)
        ranges.sortedBy { it.first }.forEach { (a, b) ->
            val x0 = (a / duration * size.width).toFloat()
            val x1 = (b / duration * size.width).toFloat()
            drawRect(kept, topLeft = Offset(x0, 0f), size = Size((x1 - x0).coerceAtLeast(1f), size.height))
        }
    }
}

// ---- plan settings (OptionsPanel.jsx with nothing selected) ------------------------------

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PlanSettings(state: EditorUiState, actions: EditorActions) {
    val planning = state.plan.status.active
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        SectionTitle(tr("videoEditor.options.planSettings"), Modifier.semantics { heading() })
        Muted(tr("videoEditor.scanMode.title"))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SCAN_MODES.forEach { (value, key) ->
                FilterChip(state.work.scanMode == value, { actions.scanMode(value) }, { Text(tr("videoEditor.scanMode.$key")) }, enabled = !planning)
            }
        }
        SCAN_MODES.firstOrNull { it.first == state.work.scanMode }?.let { Muted(tr("videoEditor.scanMode.${it.second}Tip")) }
        Muted(tr("videoEditor.options.styleRecipe"))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val names = state.recipes.map { it.name }.ifEmpty { listOf("Default") }
            names.forEach { n -> FilterChip(state.work.styleRecipeName == n, { actions.recipe(n) }, { Text(n) }) }
        }
        state.recipes.firstOrNull { it.name == state.work.styleRecipeName }?.description?.let { Muted(it) }
    }
}

// ---- the arrangement (ArrangementPreview.jsx) -------------------------------------------

private fun fmtTime(s: Double): String {
    val m = (s / 60).toInt()
    val r = s - m * 60
    return "%d:%04.1f".format(m, r)
}

@Composable
private fun ArrangementSection(state: EditorUiState) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        SectionTitle(tr("videoEditor.cards.arrangement"), Modifier.semantics { heading() })
        val plan = state.planResult
        val clips = plan?.arranged.orEmpty()
        if (clips.isEmpty()) { Muted(tr("videoEditor.arrangement.empty")); return@Column }
        Muted(tr("videoEditor.arrangement.summary", "style" to plan?.styleName, "seed" to plan?.seed))
        clips.forEachIndexed { i, c ->
            Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(MaterialTheme.colorScheme.surfaceContainer).padding(8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(c.section, Modifier.clip(RoundedCornerShape(50)).background(MaterialTheme.colorScheme.surfaceContainerHighest).padding(horizontal = 8.dp, vertical = 2.dp), style = MaterialTheme.typography.labelSmall)
                    Text("${fmtTime(c.start)}-${fmtTime(c.end)}", style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace)
                    Text(c.clipId, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelSmall)
                }
                val extras = listOfNotNull(
                    c.filter?.takeIf { it != "none" },
                    c.transitionToNext?.takeIf { i < clips.size - 1 && it != "hard-cut" }?.let { "→ $it" },
                )
                if (extras.isNotEmpty()) Text(extras.joinToString("  "), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
            }
        }
    }
}

// ---- the media library sheet (MediaLibraryPanel.jsx) ----------------------------------------

private data class FolderGroup(val id: Int, val name: String, val items: List<MediaRowDto>) {
    val latest: String get() = items.maxOfOrNull { it.stamp }.orEmpty()
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun LibrarySheet(state: EditorUiState, actions: EditorActions, onDismiss: () -> Unit) {
    var tab by rememberSaveable { mutableStateOf(0) }
    var grid by rememberSaveable { mutableStateOf(true) }
    var folderId by rememberSaveable(tab) { mutableStateOf<Int?>(null) }
    val kind = listOf("video", "audio", "image")[tab]
    val list = when (tab) { 1 -> state.audio; 2 -> state.images; else -> state.videos }
    val inBin = state.work.bin.mapNotNull { it.documentId }.toSet()
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().heightIn(min = 420.dp)) {
            Row(Modifier.padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(tr("videoEditor.cards.media"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                IconButton(onClick = { grid = true }) { Icon(Icons.Outlined.GridView, tr("videoEditor.media.gridView"), tint = if (grid) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant) }
                IconButton(onClick = { grid = false }) { Icon(Icons.Outlined.ViewList, tr("videoEditor.media.listView"), tint = if (!grid) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant) }
                IconButton(onClick = actions.reloadMedia) { Icon(Icons.Outlined.Refresh, tr("common.refresh")) }
            }
            PrimaryTabRow(selectedTabIndex = tab) {
                Tab(tab == 0, { tab = 0 }, text = { Text(tr("videoEditor.media.videoTab", "count" to state.videos.size)) })
                Tab(tab == 1, { tab = 1 }, text = { Text(tr("videoEditor.media.audioTab", "count" to state.audio.size)) })
                Tab(tab == 2, { tab = 2 }, text = { Text(tr("videoEditor.media.imageTab", "count" to state.images.size)) })
            }
            // groupByFolder.js: items in a folder are grouped under it; the rest stand alone.
            val folders = list.filter { it.folderId != null && it.folder?.id != null }.groupBy { it.folder!!.id!! }
                .map { (id, items) -> FolderGroup(id, items.first().folder?.name.orEmpty(), items.sortedByDescending { it.stamp }) }
            val loose = list.filter { it.folderId == null || it.folder?.id == null }
            val open = folderId?.let { id -> folders.firstOrNull { it.id == id } }
            Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                if (open != null) {
                    TextButton(onClick = { folderId = null }) {
                        Icon(Icons.AutoMirrored.Outlined.ArrowBack, null, Modifier.size(16.dp)); Spacer(Modifier.width(4.dp)); Text(tr("videoEditor.media.library"))
                    }
                    Text("› " + open.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelLarge)
                }
            }
            when {
                state.loadingMedia && list.isEmpty() -> Box(Modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
                list.isEmpty() -> Muted(tr("videoEditor.media.empty"), Modifier.padding(24.dp))
                else -> {
                    // A tile is a folder or a file; the grid mixes them newest first, the list puts folders first (mergeTiles).
                    val tiles: List<Any> = when {
                        open != null -> open.items
                        grid -> (folders.map { it to it.latest } + loose.map { it to it.stamp }).sortedByDescending { it.second }.map { it.first }
                        else -> folders + loose
                    }
                    val onFile = { m: MediaRowDto -> actions.addMedia(m, kind) }
                    if (grid) {
                        LazyVerticalGrid(
                            GridCells.Adaptive(104.dp), Modifier.fillMaxWidth().heightIn(max = 560.dp).navigationBarsPadding(),
                            contentPadding = PaddingValues(12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            items(tiles, key = { t -> if (t is FolderGroup) "f${t.id}" else "d${(t as MediaRowDto).id}" }) { t ->
                                when (t) {
                                    is FolderGroup -> FolderTile(t, kind) { folderId = t.id }
                                    is MediaRowDto -> MediaTile(t, kind, t.id in inBin) { onFile(t) }
                                }
                            }
                        }
                    } else {
                        LazyColumn(Modifier.fillMaxWidth().heightIn(max = 560.dp).navigationBarsPadding(), contentPadding = PaddingValues(bottom = 16.dp)) {
                            items(tiles, key = { t -> if (t is FolderGroup) "f${t.id}" else "d${(t as MediaRowDto).id}" }) { t ->
                                when (t) {
                                    is FolderGroup -> Row(
                                        Modifier.fillMaxWidth().clickable { folderId = t.id }.padding(horizontal = 16.dp, vertical = 10.dp),
                                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                                    ) {
                                        Icon(Icons.Outlined.Folder, null, Modifier.size(40.dp), tint = kindTint(kind))
                                        Column(Modifier.weight(1f)) {
                                            Text(t.name, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                            Muted(tr("videoEditor.folder.itemCount", "count" to t.items.size))
                                        }
                                    }
                                    is MediaRowDto -> Row(
                                        Modifier.fillMaxWidth().clickable { onFile(t) }.padding(horizontal = 16.dp, vertical = 8.dp),
                                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                                    ) {
                                        EditorThumb(t.id, kind, 44.dp, t.thumbnailUrl)
                                        Text(t.filename, Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                                        if (t.id in inBin) Icon(Icons.Filled.CheckCircle, null, tint = MaterialTheme.colorScheme.primary)
                                    }
                                }
                                HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun FolderTile(g: FolderGroup, kind: String, onClick: () -> Unit) {
    Column(Modifier.clip(RoundedCornerShape(10.dp)).clickable(onClick = onClick).background(MaterialTheme.colorScheme.surfaceContainer).padding(6.dp)) {
        Box(Modifier.fillMaxWidth().aspectRatio(1f), contentAlignment = Alignment.Center) {
            val first = g.items.firstOrNull()
            if (first != null && kind != "audio") EditorThumb(first.id, kind, 92.dp, first.thumbnailUrl)
            Icon(Icons.Outlined.Folder, null, Modifier.align(Alignment.BottomEnd).size(26.dp), tint = kindTint(kind))
        }
        Text(g.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelMedium)
        Text(tr("videoEditor.folder.itemCount", "count" to g.items.size), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun MediaTile(m: MediaRowDto, kind: String, inBin: Boolean, onClick: () -> Unit) {
    Column(Modifier.clip(RoundedCornerShape(10.dp)).clickable(onClick = onClick).padding(2.dp).testTag("media-${m.id}")) {
        Box(Modifier.fillMaxWidth().aspectRatio(1f)) {
            val media = LocalMachineMedia.current
            val loader = media.loader
            val thumb = m.thumbnailUrl
            if (thumb != null && loader != null && kind != "audio") {
                AsyncImage(model = media.model(thumb), contentDescription = m.filename, imageLoader = loader, contentScale = ContentScale.Crop,
                    modifier = Modifier.fillMaxSize().clip(RoundedCornerShape(8.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest))
            } else {
                EditorThumb(null, kind, 104.dp, modifier = Modifier.fillMaxSize())
            }
            if (inBin) Icon(Icons.Filled.CheckCircle, null, Modifier.align(Alignment.TopEnd).padding(4.dp).size(22.dp), tint = MaterialTheme.colorScheme.primary)
        }
        Text(m.filename, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelSmall)
    }
}

// ---- a clip's options (OptionsPanel.jsx with a bin clip selected) --------------------------

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun ClipSheet(c: BinClip, state: EditorUiState, actions: EditorActions, onPlay: (PlayableFile) -> Unit, onDismiss: () -> Unit) {
    LaunchedEffect(c.clipId) { if (c.kind == "video") c.documentId?.let(actions.clipHash) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().padding(bottom = 16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                EditorThumb(c.documentId, c.kind, 44.dp)
                Text(c.filename, Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                c.documentId?.let { id ->
                    IconButton(onClick = { onPlay(PlayableFile(id, c.filename, c.kind)) }) { Icon(Icons.Outlined.PlayArrow, tr("videoEditor.cards.preview")) }
                }
            }
            when (c.kind) {
                "audio" -> {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Filled.Star, null, Modifier.size(18.dp), tint = Color(0xFFFFA726))
                        Spacer(Modifier.width(6.dp))
                        Text(tr("videoEditor.options.useAsMaster"), Modifier.weight(1f))
                        Switch(c.isMasterSong, { actions.setMaster(c.clipId, it) }, modifier = Modifier.testTag("masterSwitch"))
                    }
                    Muted(tr("videoEditor.options.volume", "percent" to Math.round(c.volume * 100).toInt()))
                    Slider(c.volume.toFloat(), { actions.setVolume(c.clipId, Math.round(it * 20) / 20.0) }, valueRange = 0f..1f, steps = 19)
                    Muted(tr("videoEditor.options.masterHint"))
                }
                "image" -> Muted(tr("videoEditor.options.imageSoon"))
                else -> DirectorsNotes(c, state, actions)
            }
            OutlinedButton(onClick = { actions.remove(c.clipId); onDismiss() }, colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error)) {
                Icon(Icons.Outlined.Close, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(tr("videoEditor.bin.remove"))
            }
        }
    }
}

/** DirectorsNotesPanel.jsx: the Art Director's read of a clip, every field the person may change, and Re-analyze. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DirectorsNotes(c: BinClip, state: EditorUiState, actions: EditorActions) {
    val a = state.analysis(c.clipId)
    if (a == null) { Muted(tr("videoEditor.notes.selectClip")); return }
    val set = { key: String, v: kotlinx.serialization.json.JsonElement -> actions.override(c.clipId, key, v) }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(tr("videoEditor.notes.title"), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
        if (a.editorFlag("cached")) {
            Text(tr("videoEditor.notes.cached"), Modifier.border(1.dp, MaterialTheme.colorScheme.outline, RoundedCornerShape(50)).padding(horizontal = 8.dp, vertical = 1.dp), style = MaterialTheme.typography.labelSmall)
        }
    }
    val hash = c.documentId?.let { state.clipHashes[it] }
    if (hash != null) {
        val media = LocalMachineMedia.current
        val loader = media.loader
        if (loader != null) Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            (0..2).forEach { i ->
                AsyncImage(
                    model = media.model("api/video-editor/vision/frames/$hash/$i"), contentDescription = tr("videoEditor.notes.frameAlt", "number" to i + 1),
                    imageLoader = loader, contentScale = ContentScale.Crop,
                    modifier = Modifier.weight(1f).aspectRatio(16f / 9f).clip(RoundedCornerShape(4.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest),
                )
            }
        }
    }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        NoteChoice(tr("videoEditor.notes.subject"), a.editorStr("subject"), DirectorsNotes.SUBJECTS) { set("subject", JsonPrimitive(it)) }
        NoteChoice(tr("videoEditor.notes.energy"), a.editorStr("energy"), DirectorsNotes.ENERGIES) { set("energy", JsonPrimitive(it)) }
        NoteChoice(tr("videoEditor.notes.palette"), a.editorStr("dominant_palette"), DirectorsNotes.PALETTES) { set("dominant_palette", JsonPrimitive(it)) }
        NoteChoice(tr("videoEditor.notes.motion"), a.editorStr("motion"), DirectorsNotes.MOTIONS) { set("motion", JsonPrimitive(it)) }
        NoteChoice(tr("videoEditor.notes.mood"), a.editorStr("mood"), DirectorsNotes.MOODS) { set("mood", JsonPrimitive(it)) }
    }
    HorizontalDivider()
    Muted(tr("videoEditor.notes.filter"))
    val filter = a.editorStr("recommended_filter") ?: "none"
    FilterChip(filter == "none", { set("recommended_filter", JsonPrimitive("none")) }, { Text("none") })
    DirectorsNotes.FILTERS.forEach { (cat, slugs) ->
        Text(tr("videoEditor.notes.filter$cat").uppercase(), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            slugs.forEach { slug -> FilterChip(filter == slug, { set("recommended_filter", JsonPrimitive(slug)) }, { Text(slug) }) }
        }
    }
    Muted(tr("videoEditor.notes.bestFitFor"))
    val fit = a.editorStrings("best_section_fit")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        DirectorsNotes.SECTIONS.forEach { s ->
            FilterChip(s in fit, { set("best_section_fit", JsonArray(DirectorsNotes.toggleSection(fit, s).map(::JsonPrimitive))) }, { Text(s) })
        }
    }
    val rescanning = state.rescanning == c.clipId
    OutlinedButton(onClick = { actions.reanalyze(c.clipId) }, enabled = !rescanning) {
        if (rescanning) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Icon(Icons.Outlined.Refresh, null, Modifier.size(18.dp))
        Spacer(Modifier.width(6.dp))
        Text(if (rescanning) tr("videoEditor.notes.reanalyzing") else tr("videoEditor.notes.reanalyze"))
    }
    Muted(tr("videoEditor.notes.overridesHint"))
}

/** CycleChip as a menu: the field and its value; a tap lists the choices. */
@Composable
private fun NoteChoice(label: String, value: String?, options: List<String>, onPick: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        AssistChip(onClick = { open = true }, label = { Text("$label: ${value ?: "—"}") })
        DropdownMenu(open, { open = false }) {
            options.forEach { o ->
                DropdownMenuItem(
                    { Text(o, color = if (o == value) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface) },
                    { open = false; onPick(o) },
                    trailingIcon = { if (o == value) Icon(Icons.Outlined.Check, null) },
                )
            }
        }
    }
}

// ---- a text overlay's properties -----------------------------------------------------------

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TextSheet(t: TextElement, actions: EditorActions, onDismiss: () -> Unit) {
    fun update(vararg p: Pair<String, kotlinx.serialization.json.JsonElement>) = actions.updateText(t.id, arrayOf(*p))
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().padding(bottom = 16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(tr("videoEditor.options.textProperties"), style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
            OutlinedTextField(t.text, { update("text" to JsonPrimitive(it)) }, label = { Text(tr("videoEditor.options.text")) }, modifier = Modifier.fillMaxWidth())
            Muted(tr("videoEditor.options.fontSize", "size" to t.fontSize))
            Slider(t.fontSize.toFloat(), { update("fontSize" to JsonPrimitive(it.toInt())) }, valueRange = 12f..144f)
            OutlinedTextField(t.fontColor, { update("fontColor" to JsonPrimitive(it)) }, label = { Text(tr("videoEditor.options.color")) }, singleLine = true, modifier = Modifier.fillMaxWidth())
            Muted(tr("videoEditor.options.rotation", "rotation" to t.rotation))
            Slider(t.rotation.toFloat(), { update("rotation" to JsonPrimitive(it.toInt())) }, valueRange = -180f..180f)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                val number = androidx.compose.foundation.text.KeyboardOptions(keyboardType = KeyboardType.Number)
                OutlinedTextField(t.x.toString(), { update("x" to JsonPrimitive(it.toIntOrNull() ?: 0)) }, label = { Text(tr("videoEditor.options.x")) }, singleLine = true, keyboardOptions = number, modifier = Modifier.weight(1f))
                OutlinedTextField(t.y.toString(), { update("y" to JsonPrimitive(it.toIntOrNull() ?: 0)) }, label = { Text(tr("videoEditor.options.y")) }, singleLine = true, keyboardOptions = number, modifier = Modifier.weight(1f))
            }
            OutlinedButton(onClick = { actions.deleteText(t.id); onDismiss() }, colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error)) {
                Icon(Icons.Outlined.Delete, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(tr("videoEditor.options.deleteElement"))
            }
        }
    }
}

// ---- open a project (OpenProjectDialog.jsx) -----------------------------------------------

/** OpenProjectDialog.jsx:formatEdited */
@Composable
private fun edited(value: String?): String {
    if (value == null) return tr("videoEditor.openProject.never")
    val then = runCatching { java.time.OffsetDateTime.parse(value).toInstant().toEpochMilli() }.getOrNull()
        ?: return tr("videoEditor.openProject.unknown")
    val sec = (System.currentTimeMillis() - then) / 1000
    if (sec < 60) return tr("videoEditor.openProject.justNow")
    val min = sec / 60
    if (min < 60) return tr("videoEditor.openProject.minutesAgo", "minutes" to min)
    val hr = min / 60
    if (hr < 24) return tr("videoEditor.openProject.hoursAgo", "hours" to hr)
    val days = hr / 24
    if (days < 7) return tr("videoEditor.openProject.daysAgo", "days" to days)
    return android.text.format.DateFormat.getDateFormat(LocalContext.current).format(java.util.Date(then))
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ProjectsSheet(state: EditorUiState, actions: EditorActions, onDismiss: () -> Unit) {
    var search by rememberSaveable { mutableStateOf("") }
    var confirming by remember { mutableStateOf<String?>(null) }
    val all = state.projects.orEmpty()
    val shown = search.trim().lowercase().let { q -> if (q.isEmpty()) all else all.filter { it.name.lowercase().contains(q) } }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().heightIn(min = 360.dp)) {
            Text(tr("videoEditor.openProject.title"), Modifier.padding(horizontal = 16.dp).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            SearchField(search, { search = it }, tr("videoEditor.openProject.search"), Modifier.padding(16.dp))
            state.projectsError?.let { e ->
                Text(tr("videoEditor.openProject.listFailed") + ": " + errorText(e), Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            }
            when {
                state.projectsLoading && all.isEmpty() -> Box(Modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
                shown.isEmpty() -> Muted(if (all.isEmpty()) tr("videoEditor.openProject.none") else tr("videoEditor.openProject.noMatch"), Modifier.padding(24.dp))
                else -> LazyColumn(Modifier.navigationBarsPadding(), contentPadding = PaddingValues(bottom = 16.dp)) {
                    items(shown, key = { it.id }) { p ->
                        ProjectRow(p, p.id == (state.meta?.id ?: state.currentProjectId), confirming == p.id, state.deletingId == p.id,
                            onOpen = { actions.open(p.id); onDismiss() },
                            onAskDelete = { confirming = p.id },
                            onDelete = { actions.deleteProject(p.id); confirming = null },
                            onCancel = { confirming = null },
                        )
                        HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
                    }
                }
            }
        }
    }
}

@Composable
private fun ProjectRow(
    p: EditorProjectSummaryDto, current: Boolean, confirming: Boolean, deleting: Boolean,
    onOpen: () -> Unit, onAskDelete: () -> Unit, onDelete: () -> Unit, onCancel: () -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(horizontal = 16.dp, vertical = 10.dp).testTag("project-${p.id}"),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (p.posterDocumentId != null) EditorThumb(p.posterDocumentId, "video", 56.dp)
        else Box(Modifier.size(56.dp).clip(RoundedCornerShape(6.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest), contentAlignment = Alignment.Center) {
            Icon(Icons.Outlined.MovieFilter, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(p.name, Modifier.weight(1f, fill = false), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge)
                if (current) Text(" " + tr("videoEditor.openProject.current"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
            }
            Muted(tr("videoEditor.openProject.edited", "when" to edited(p.updatedAt)) + " · " + tr("videoEditor.openProject.clipCount", "count" to (p.clipCount ?: 0)))
        }
        when {
            deleting -> CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
            confirming -> {
                IconButton(onClick = onDelete) { Icon(Icons.Outlined.Check, tr("videoEditor.openProject.confirmDelete"), tint = MaterialTheme.colorScheme.error) }
                IconButton(onClick = onCancel) { Icon(Icons.Outlined.Close, tr("videoEditor.openProject.cancelDelete")) }
            }
            else -> IconButton(onClick = onAskDelete) { Icon(Icons.Outlined.Delete, tr("videoEditor.openProject.delete")) }
        }
    }
}

