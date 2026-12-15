package com.guaardvark.mobile.ui.directors

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.MusicVideo
import androidx.compose.material.icons.outlined.PlayArrow
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.ClipDto
import com.guaardvark.mobile.net.CutPlanDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.MusicVideoDto
import com.guaardvark.mobile.net.MvProgressDto
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.MediaPlayer
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import com.guaardvark.mobile.ui.theme.GxStatus

/**
 * MusicVideoPage.jsx on the phone: the list, and a video's whole run: the progress meter with
 * its stages, ETA and one cell per cut, the gates (analysis, the cost approval, held cuts), the
 * finished video in a full-screen player, and the plan with each cut's prompt, storyboard and
 * rendered clip. New videos, plan and cut edits, storyboards, duplicate and versions are on the
 * web page, one tap away.
 */

data class MusicVideoActions(
    val select: (Int?) -> Unit = {},
    val approve: () -> Unit = {},
    val cancel: () -> Unit = {},
    val keepCut: (Int) -> Unit = {},
    val rerenderCut: (Int) -> Unit = {},
    val clearMessage: () -> Unit = {},
    val analyze: () -> Unit = {},
    val revise: () -> Unit = {},
    val replan: () -> Unit = {},
    val reassemble: () -> Unit = {},
    val rename: (String) -> Unit = {},
    val delete: (Int) -> Unit = {},
)

@Composable
private fun ActiveWhileShownMv(vm: DirectorViewModel) {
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
}

@Composable
fun MusicVideoScreen(nav: DirectorNav, vm: MusicVideoViewModel = hiltViewModel()) {
    ActiveWhileShownMv(vm)
    val state by vm.state.collectAsStateWithLifecycle()
    BackHandler(state.selected != null) { vm.select(null) }
    val media = rememberMachineMedia(vm.machineId(), vm.clientNow())
    val pulling by vm.pulls.refreshing.collectAsStateWithLifecycle()
    CompositionLocalProvider(LocalMachineMedia provides media) {
        RefreshBox(pulling, { vm.pull() }, Modifier.fillMaxSize()) {
        MusicVideoContent(state, MusicVideoActions(
            select = vm::select, approve = { vm.approve() }, cancel = { vm.cancel() },
            keepCut = { vm.keepCut(it) }, rerenderCut = { vm.rerenderCut(it) }, clearMessage = vm::clearMessage,
            analyze = { vm.analyze() }, revise = { vm.revise() }, replan = { vm.replan() }, reassemble = { vm.reassemble() },
            rename = vm::rename, delete = { vm.delete(it) },
        ), nav)
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Words and colors, as the page has them

private val STAGE_LABEL_KEYS = setOf("draft", "analyzing", "awaiting_approval", "generating", "assembling", "complete", "cancelled", "failed")

/** MusicVideoPage.jsx:stageLabel */
@Composable
fun mvStage(v: MusicVideoDto): String {
    if (!v.hasPlan && v.currentStage == "awaiting_approval") return tr("musicVideo.stage.needsAnalysis")
    if (!v.hasPlan && v.failed) return tr("musicVideo.stage.analysisFailed")
    if (!v.hasPlan && v.cancelled) return tr("musicVideo.stage.cancelledNoPlan")
    // A failed or cancelled status outranks the stage it stopped in.
    val stopped = Regex("^(failed|cancelled)").find(v.status.orEmpty())?.groupValues?.get(1)
    val raw = stopped ?: v.currentStage ?: v.status ?: return tr("musicVideo.stage.unknown")
    return if (raw in STAGE_LABEL_KEYS) tr("musicVideo.stage.$raw") else raw.replace('_', ' ')
}

/** MusicVideoPage.jsx:stageColor */
@Composable
private fun mvStageColor(v: MusicVideoDto): Color = when {
    v.cancelled -> MaterialTheme.colorScheme.onSurfaceVariant
    v.failed -> MaterialTheme.colorScheme.error
    v.currentStage == "complete" -> GxStatus.ok
    v.currentStage == "awaiting_approval" -> GxStatus.working
    v.currentStage in setOf("generating", "assembling", "analyzing") -> MaterialTheme.colorScheme.primary
    else -> MaterialTheme.colorScheme.onSurfaceVariant
}

@Composable
private fun stateColor(state: String?): Color = when (state) {
    "done" -> GxStatus.ok
    "active" -> MaterialTheme.colorScheme.primary
    "queued", "waiting", "held" -> GxStatus.working
    "failed" -> MaterialTheme.colorScheme.error
    "rendering" -> MaterialTheme.colorScheme.tertiary
    else -> MaterialTheme.colorScheme.outlineVariant
}

/** musicVideoProgressModel.js:formatDuration */
private fun formatDuration(seconds: Double?): String {
    if (seconds == null || seconds < 0) return ""
    val s = Math.round(seconds)
    val h = s / 3600
    val m = (s % 3600) / 60
    val sec = s % 60
    return when {
        h > 0 -> "${h}h ${"%02d".format(m)}m"
        m > 0 -> "${m}m ${"%02d".format(sec)}s"
        else -> "${sec}s"
    }
}

private fun clock(seconds: Double?): String {
    val t = Math.round(seconds ?: 0.0)
    return "%d:%02d".format(t / 60, t % 60)
}

/** musicVideoProgressModel.js:clipCellState */
private fun clipCellState(c: ClipDto, currentIndex: Int?): String = when {
    c.status == "cancelled" -> "cancelled"
    c.status == "failed" -> "failed"
    c.status == "done" && c.review?.state == "needs_review" -> "held"
    c.status == "done" -> "done"
    currentIndex != null && c.index == currentIndex -> "rendering"
    else -> "pending"
}

@Composable
private fun Pill(text: String, color: Color) {
    Text(
        text, Modifier.background(color.copy(alpha = 0.14f), RoundedCornerShape(50)).padding(horizontal = 8.dp, vertical = 2.dp),
        style = MaterialTheme.typography.labelSmall, color = color, maxLines = 1, overflow = TextOverflow.Ellipsis,
    )
}

@Composable
private fun Note(text: String, tone: String, action: (@Composable RowScope.() -> Unit)? = null) {
    val colors = MaterialTheme.colorScheme
    val (bg, fg) = when (tone) {
        "error" -> colors.errorContainer to colors.onErrorContainer
        "warning" -> GxStatus.working.copy(alpha = 0.16f) to colors.onSurface
        else -> colors.surfaceContainerHigh to colors.onSurface
    }
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(bg).padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(text, color = fg, style = MaterialTheme.typography.bodyMedium)
        action?.let { Row(verticalAlignment = Alignment.CenterVertically, content = it) }
    }
}

@Composable
private fun MvMessage(m: DirectorMessage?, refusal: GxError.Refused?, onDismiss: () -> Unit, onAddKey: () -> Unit) {
    refusal?.let { RefusalNotice(it, onAddKey) }
    m ?: return
    val text = m.text ?: m.key?.let { tr(it, *m.args.toList().toTypedArray()) } ?: return
    Note(plain(text), if (m.warning) "error" else "info") { TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) } }
}

// ---------------------------------------------------------------------------------------------
// The list

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun MusicVideoContent(state: MusicVideoUiState, actions: MusicVideoActions, nav: DirectorNav) {
    var confirmRemove by remember { mutableStateOf<MusicVideoDto?>(null) }
    if (state.selected == null) {
        LazyColumn(Modifier.fillMaxSize().testTag("musicVideos"), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(tr("musicVideo.list.title"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleLarge)
                        FilledTonalButton(onClick = { nav.openWeb("/music-video") }, modifier = Modifier.testTag("newMusicVideo")) { Text(tr("musicVideo.create.title")) }
                    }
                    Text(tr("musicVideo.page.subtitle"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            item { MvMessage(state.message, state.refusal, actions.clearMessage, nav.addKey) }
            state.listError?.let { e -> item { Note(tr("musicVideo.list.loadFailed", "reason" to errorText(e)), "error") } }
            if (state.list.isEmpty() && state.listError == null) item {
                Text(tr("musicVideo.list.none"), Modifier.fillMaxWidth().padding(vertical = 32.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            items(state.list, key = { it.id }) { v ->
                var menu by remember { mutableStateOf(false) }
                Card(Modifier.fillMaxWidth().testTag("mv-${v.id}").combinedClickable(onClick = { actions.select(v.id) }, onLongClick = { menu = true })) {
                    Row(Modifier.padding(start = 12.dp, top = 6.dp, bottom = 10.dp), verticalAlignment = Alignment.Top) {
                        Column(Modifier.weight(1f).padding(top = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(v.name, style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Pill(mvStage(v), mvStageColor(v))
                                v.projectName?.let { Pill(it, MaterialTheme.colorScheme.onSurfaceVariant) }
                                if (v.clipsNeedingReview > 0) Pill(tr("video.cutQuality.held", "count" to v.clipsNeedingReview), GxStatus.working)
                            }
                            if (v.running) CompactProgress(v.progress)
                        }
                        Box {
                            IconButton(onClick = { menu = true }) { Icon(Icons.Outlined.MoreVert, tr("musicVideo.list.remove")) }
                            DropdownMenu(menu, { menu = false }) {
                                DropdownMenuItem(text = { Text(tr("musicVideo.list.remove"), color = MaterialTheme.colorScheme.error) }, onClick = { menu = false; confirmRemove = v })
                            }
                        }
                    }
                }
            }
        }
    } else {
        MusicVideoDetail(state, actions, nav, onRemove = { confirmRemove = it })
    }
    confirmRemove?.let { v ->
        AlertDialog(
            onDismissRequest = { confirmRemove = null },
            text = { Text(tr("musicVideo.page.removeConfirm", "name" to v.name)) },
            confirmButton = { TextButton(onClick = { confirmRemove = null; actions.delete(v.id) }, modifier = Modifier.testTag("confirmRemoveMv")) { Text(tr("musicVideo.list.remove"), color = MaterialTheme.colorScheme.error) } },
            dismissButton = { TextButton(onClick = { confirmRemove = null }) { Text(tr("common.cancel")) } },
        )
    }
}

/** MusicVideoProgress compact: the bar and one line, for list rows. */
@Composable
private fun CompactProgress(p: MvProgressDto?) {
    val pct = p?.overallPct
    val stages = p?.stages.orEmpty().filter { it.state != "skipped" }
    val active = stages.firstOrNull { it.state in setOf("active", "queued", "waiting", "failed", "cancelled") }
    if (pct == null) {
        LinearProgressIndicator(Modifier.fillMaxWidth().padding(end = 12.dp))
        Text(tr("video.progress.working"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        return
    }
    LinearProgressIndicator({ (pct / 100).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth().padding(end = 12.dp))
    Text("${Math.round(pct)}%" + (active?.let { " · " + (it.message ?: it.label.orEmpty()) } ?: ""), style = MaterialTheme.typography.labelSmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
}

// ---------------------------------------------------------------------------------------------
// One video

/** What the full-screen player is playing: the finished video or one cut's clip. */
private data class Playing(val path: String, val version: String?, val title: String? = null, val cut: Int? = null)

@Composable
private fun MusicVideoDetail(state: MusicVideoUiState, actions: MusicVideoActions, nav: DirectorNav, onRemove: (MusicVideoDto) -> Unit) {
    val v = state.detail
    var confirmCancel by remember { mutableStateOf(false) }
    var confirmRevise by remember { mutableStateOf(false) }
    var confirmReplan by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf<String?>(null) }
    var playing by remember { mutableStateOf<Playing?>(null) }
    var menu by remember { mutableStateOf(false) }
    val list = rememberLazyListState()
    var cutSheet by remember { mutableStateOf<Int?>(null) }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { actions.select(null) }) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, tr("musicVideo.list.title")) }
            Text(v?.name ?: "", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (v != null) IconButton(onClick = { renaming = v.name }) { Icon(Icons.Outlined.Edit, tr("musicVideo.detail.rename")) }
            Box {
                IconButton(onClick = { menu = true }) { Icon(Icons.Outlined.MoreVert, stringResource(R.string.open_in_web_ui)) }
                DropdownMenu(menu, { menu = false }) {
                    DropdownMenuItem(text = { Text(stringResource(R.string.open_in_web_ui)) }, onClick = { menu = false; nav.openWeb("/music-video") })
                    if (v != null) DropdownMenuItem(text = { Text(tr("musicVideo.list.remove"), color = MaterialTheme.colorScheme.error) }, onClick = { menu = false; onRemove(v) })
                }
            }
        }
        LazyColumn(Modifier.fillMaxSize().testTag("musicVideo"), state = list, contentPadding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            item { MvMessage(state.message, state.refusal, actions.clearMessage, nav.addKey) }
            if (v == null) {
                item { Box(Modifier.fillMaxWidth().padding(40.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() } }
                return@LazyColumn
            }
            item {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Pill(mvStage(v), mvStageColor(v))
                        v.projectName?.let { Pill(it, MaterialTheme.colorScheme.onSurfaceVariant) }
                    }
                    v.stylePrompt?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 4, overflow = TextOverflow.Ellipsis) }
                }
            }
            // The finished video first: it is what the person came for.
            if (v.currentStage == "complete" && v.outputDocumentId != null) item {
                FinishedVideo(v) { playing = Playing(downloadPath(v.outputDocumentId!!), v.updatedAt, v.name) }
            }
            item { ProgressMeter(v, onCut = { idx -> cutSheet = idx }) }
            if (!v.hasPlan && v.currentStage != "analyzing") item {
                Note(
                    plain(if (v.failed) tr("musicVideo.detail.analysisFailed", "error" to (v.errorText?.let { ": $it" } ?: ""))
                        else tr("musicVideo.detail.notAnalyzed", "stuck" to if (v.currentStage == "awaiting_approval") " " + tr("musicVideo.detail.stuckAtGate") else "")),
                    if (v.failed) "error" else "info",
                ) {
                    Button(onClick = actions.analyze, enabled = !state.busy, modifier = Modifier.testTag("continueAnalyze")) {
                        Text(if (v.failed || v.cancelled) tr("musicVideo.detail.retryAnalysis") else tr("musicVideo.detail.continueAnalyze"))
                    }
                    if (v.currentStage == "awaiting_approval") TextButton(onClick = { confirmCancel = true }, enabled = !state.busy) { Text(tr("musicVideo.detail.cancel"), color = MaterialTheme.colorScheme.error) }
                }
            }
            if (v.currentStage == "analyzing" && !v.failed) item {
                Note(tr("musicVideo.detail.analyzing"), "info") {
                    if (!v.cancelled) OutlinedButton(onClick = { confirmCancel = true }, enabled = !state.busy) { Text(tr("musicVideo.detail.cancelAnalysis"), color = MaterialTheme.colorScheme.error) }
                }
            }
            if (v.atGate) item { Gate(v, state.busy, actions, onCancel = { confirmCancel = true }) }
            if (v.currentStage == "generating") item {
                Note(tr("musicVideo.detail.generatingClips", "done" to v.clipsDone, "total" to v.clipCount), "info") {
                    OutlinedButton(onClick = { confirmCancel = true }, enabled = !state.busy) { Text(tr("musicVideo.detail.cancelGeneration"), color = MaterialTheme.colorScheme.error) }
                }
            }
            val held = v.clips.filter { it.held }
            if (v.currentStage in setOf("generating", "assembling", "complete") && held.isNotEmpty()) {
                item { Text(tr("video.cutQuality.title") + " — " + tr("video.cutQuality.held", "count" to held.size), style = MaterialTheme.typography.titleSmall) }
                items(held, key = { "held-${it.index}" }) { c ->
                    HeldCut(v, c, state.busy, actions, onPlay = { playing = Playing("api/music-video/${v.id}/clip/${c.index}?r=${c.rerenders ?: 0}", "${c.rerenders ?: 0}", cut = c.index) })
                }
            }
            if (v.currentStage == "assembling" && !v.failed) item {
                Note(tr("musicVideo.detail.assembling"), "info") {
                    OutlinedButton(onClick = { confirmCancel = true }, enabled = !state.busy) { Text(tr("musicVideo.detail.cancelAssembly"), color = MaterialTheme.colorScheme.error) }
                }
            }
            if (v.currentStage == "complete" && v.outputDocumentId == null) item {
                Note(tr("musicVideo.detail.notInLibrary"), "warning") {
                    TextButton(onClick = actions.reassemble, enabled = !state.busy) { Text(tr("musicVideo.detail.reassemble")) }
                }
            }
            if (v.failed && v.hasPlan) item {
                Note(plain(tr("musicVideo.detail.failedAtStage", "stage" to v.errorStage, "error" to (v.errorText ?: tr("musicVideo.detail.unknownError")))), "error") {
                    if (v.status == "failed_assembling") TextButton(onClick = actions.reassemble, enabled = !state.busy) { Text(tr("musicVideo.detail.reassemble")) }
                }
            }
            if (v.reopenable) item {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Button(onClick = { confirmRevise = true }, enabled = !state.busy, modifier = Modifier.testTag("reviseMv")) { Text(tr("musicVideo.detail.revise")) }
                    OutlinedButton(onClick = { confirmReplan = true }, enabled = !state.busy) { Text(tr("musicVideo.detail.rerenderAll")) }
                }
            }
            if (v.cutPlan.isNotEmpty()) {
                item { PlanHeader(v) }
                items(v.cutPlan.withIndex().toList(), key = { (i, c) -> "cut-${c.index ?: i}" }) { (i, c) ->
                    val index = c.index ?: i
                    val clip = v.clips.firstOrNull { it.index == index }
                    CutCard(v, index, c, clip, onPlay = { playing = Playing("api/music-video/${v.id}/clip/$index?r=${clip?.rerenders ?: 0}", "${v.updatedAt}-${clip?.rerenders ?: 0}", cut = index) })
                }
            }
            item {
                HorizontalDivider(Modifier.padding(vertical = 4.dp))
                Text(tr("musicVideo.detail.footer", "cuts" to v.cutCount, "done" to v.clipsDone, "total" to v.clipCount), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                // Plan and cut edits, storyboards, duplicate and versions are on the web page.
                OutlinedButton(onClick = { nav.openWeb("/music-video") }, modifier = Modifier.padding(top = 8.dp)) { Text(stringResource(R.string.open_in_web_ui)) }
            }
        }
    }
    // A tap on a cut's cell opens that cut: its storyboard, prompt and rendered clip.
    val sheetFor = cutSheet
    if (sheetFor != null && v != null) {
        val c = v.cutPlan.firstOrNull { it.index == sheetFor } ?: v.cutPlan.getOrNull(sheetFor)
        val clip = v.clips.firstOrNull { it.index == sheetFor }
        @OptIn(ExperimentalMaterial3Api::class)
        ModalBottomSheet(onDismissRequest = { cutSheet = null }) {
            Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp).navigationBarsPadding().padding(bottom = 16.dp)) {
                CutCard(v, sheetFor, c ?: CutPlanDto(index = sheetFor), clip, startOpen = true, onPlay = {
                    cutSheet = null
                    playing = Playing("api/music-video/${v.id}/clip/$sheetFor?r=${clip?.rerenders ?: 0}", "${v.updatedAt}-${clip?.rerenders ?: 0}", cut = sheetFor)
                })
            }
        }
    }
    val vv = v
    if (confirmCancel && vv != null) {
        AlertDialog(
            onDismissRequest = { confirmCancel = false },
            text = { Text(if (vv.currentStage == "analyzing") tr("musicVideo.page.cancelAnalysisConfirm") else tr("musicVideo.page.cancelGenerationConfirm")) },
            confirmButton = { TextButton(onClick = { confirmCancel = false; actions.cancel() }, modifier = Modifier.testTag("confirmCancel")) { Text(stringResource(R.string.work_stop), color = MaterialTheme.colorScheme.error) } },
            dismissButton = { TextButton(onClick = { confirmCancel = false }) { Text(stringResource(R.string.work_keep_going)) } },
        )
    }
    if (confirmRevise) {
        AlertDialog(
            onDismissRequest = { confirmRevise = false },
            text = { Text(tr("musicVideo.page.reviseConfirm")) },
            confirmButton = { TextButton(onClick = { confirmRevise = false; actions.revise() }) { Text(tr("musicVideo.detail.revise")) } },
            dismissButton = { TextButton(onClick = { confirmRevise = false }) { Text(tr("common.cancel")) } },
        )
    }
    if (confirmReplan) {
        AlertDialog(
            onDismissRequest = { confirmReplan = false },
            text = { Text(tr("musicVideo.detail.replanConfirm")) },
            confirmButton = { TextButton(onClick = { confirmReplan = false; actions.replan() }) { Text(tr("musicVideo.detail.rerenderAll")) } },
            dismissButton = { TextButton(onClick = { confirmReplan = false }) { Text(tr("common.cancel")) } },
        )
    }
    renaming?.let { current ->
        var name by remember { mutableStateOf(current) }
        AlertDialog(
            onDismissRequest = { renaming = null },
            title = { Text(tr("musicVideo.detail.rename")) },
            text = { OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text(tr("musicVideo.detail.nameAria")) }, singleLine = true) },
            confirmButton = { TextButton(onClick = { renaming = null; actions.rename(name) }, enabled = name.isNotBlank()) { Text(stringResource(android.R.string.ok)) } },
            dismissButton = { TextButton(onClick = { renaming = null }) { Text(tr("common.cancel")) } },
        )
    }
    playing?.let { p -> FullScreenPlayer(p, onClose = { playing = null }) }
}

@Composable
private fun Gate(v: MusicVideoDto, busy: Boolean, actions: MusicVideoActions, onCancel: () -> Unit) {
    Card(Modifier.fillMaxWidth().testTag("mvGate"), colors = CardDefaults.cardColors(containerColor = GxStatus.working.copy(alpha = 0.14f))) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(tr("musicVideo.detail.planReady") + " " + if (v.clips.any { it.storyboardPath != null }) tr("musicVideo.detail.storyboardsReady") else tr("musicVideo.detail.storyboardsFirst"))
            Text(plain(tr("musicVideo.detail.estimate", "time" to v.estimate?.estimatedHuman)), style = MaterialTheme.typography.titleSmall)
            val toRender = v.cutsToRender
            if (toRender != null && toRender < v.cutCount) Text(plain(tr("musicVideo.detail.onlySomeRender", "count" to toRender, "total" to v.cutCount)), style = MaterialTheme.typography.bodySmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = actions.approve, enabled = !busy, modifier = Modifier.testTag("approveMv"),
                    colors = ButtonDefaults.buttonColors(containerColor = GxStatus.working, contentColor = Color.Black)) { Text(tr("musicVideo.detail.approve")) }
                OutlinedButton(onClick = onCancel, enabled = !busy) { Text(tr("musicVideo.detail.cancel"), color = MaterialTheme.colorScheme.error) }
            }
        }
    }
}

/** MusicVideoProgress: the stages, the overall bar with ETA and elapsed time, and one cell per cut. */
@Composable
private fun ProgressMeter(v: MusicVideoDto, onCut: (Int) -> Unit) {
    val p = v.progress
    val stages = p?.stages?.filter { it.state != "skipped" }
    if (p == null || stages == null || p.overallPct == null) {
        if (v.running) Column(Modifier.testTag("mvProgress")) {
            LinearProgressIndicator(Modifier.fillMaxWidth())
            Text(tr("video.progress.working"), style = MaterialTheme.typography.labelSmall)
        }
        return
    }
    if (v.currentStage == "complete" && v.clips.isEmpty()) return
    val active = stages.firstOrNull { it.state in setOf("active", "queued", "waiting", "failed", "cancelled") }
    val failed = stages.any { it.state == "failed" }
    val pct: Double = p.overallPct ?: 0.0
    val eta = p.etaSeconds?.let { tr(if (p.etaBasis == "measured") "video.progress.etaMeasured" else "video.progress.etaEstimate", "duration" to formatDuration(it)) }
    val elapsed = p.elapsedSeconds?.let { tr("video.progress.elapsed", "duration" to formatDuration(it)) }
    Card(Modifier.fillMaxWidth().testTag("mvProgress")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            // The stepper, one chip per stage, sideways on a phone.
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                stages.forEachIndexed { i, s ->
                    if (i > 0) Text("›", color = MaterialTheme.colorScheme.onSurfaceVariant)
                    val sub = when {
                        s.state == "done" && s.durationS != null -> formatDuration(s.durationS)
                        s.state in setOf("active", "queued") && (s.pct ?: 0.0) > 0 -> "${Math.round(s.pct!!)}%"
                        else -> s.state?.let { tr("video.progress.state.$it") }.orEmpty()
                    }
                    Column(Modifier.background(stateColor(s.state).copy(alpha = 0.12f), RoundedCornerShape(10.dp)).padding(horizontal = 8.dp, vertical = 4.dp)) {
                        Text(s.label ?: s.key, style = MaterialTheme.typography.labelMedium, color = if (s.state == "failed") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                        if (sub.isNotBlank()) Text(sub, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
            Row(verticalAlignment = Alignment.Bottom) {
                Text("${Math.round(pct)}%" + (active?.let { " · " + (it.message ?: it.label.orEmpty()) } ?: ""), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                Text(listOfNotNull(eta, elapsed).filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            LinearProgressIndicator(
                { (pct / 100).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(4.dp)),
                color = if (failed) MaterialTheme.colorScheme.error else if (active?.state == "queued") GxStatus.working else MaterialTheme.colorScheme.primary,
            )
            if (active != null && active.state != "active") Pill(tr("video.progress.state.${active.state}"), stateColor(active.state))
            val clips = v.clips.filter { it.status != "cancelled" }
            if (clips.isNotEmpty()) {
                val cur = p.currentClip
                val genDetail = p.stages?.firstOrNull { it.key == "generating" }?.detail
                if (cur != null && genDetail != null) {
                    var line = tr("video.progress.clipOf", "position" to (cur.position ?: ((cur.index ?: 0) + 1)), "total" to (genDetail.clipCount ?: 0))
                    cur.substageLabel?.let { line += " · $it" }
                    cur.steps?.let { line += " ${cur.step ?: 0}/$it" }
                    if (cur.queued) line += " · " + tr("video.progress.waitingForGpu")
                    Text(line, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp), modifier = Modifier.testTag("mvClipStrip")) {
                    clips.forEach { c ->
                        val st = clipCellState(c, cur?.index)
                        val label = tr("video.progress.cutAria", "index" to c.index, "state" to tr("video.progress.cell.$st"))
                        Box(
                            Modifier.size(18.dp).clip(RoundedCornerShape(4.dp)).background(stateColor(st)).clickable(onClickLabel = label) { onCut(c.index) }
                                .then(if (st == "rendering") Modifier.background(Color.White.copy(alpha = 0.25f)) else Modifier),
                        )
                    }
                }
            }
        }
    }
}

/** The finished video's poster: its first storyboard, a play button, and a full-screen player behind it. */
@Composable
private fun FinishedVideo(v: MusicVideoDto, onPlay: () -> Unit) {
    val media = LocalMachineMedia.current
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(tr("musicVideo.detail.done"), style = MaterialTheme.typography.titleMedium)
        Box(
            Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(14.dp)).background(Color.Black).clickable(onClick = onPlay).testTag("playMusicVideo"),
            contentAlignment = Alignment.Center,
        ) {
            val poster = v.clips.firstOrNull { it.storyboardPath != null }
            val loader = media.loader
            if (poster != null && loader != null) {
                AsyncImage(model = media.model("api/music-video/${v.id}/storyboard/${poster.index}?v=${v.updatedAt}"), contentDescription = null, imageLoader = loader,
                    contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize(), alpha = 0.7f)
            } else Icon(Icons.Outlined.MusicVideo, null, Modifier.size(64.dp).align(Alignment.TopStart).padding(12.dp), tint = Color.White.copy(alpha = 0.4f))
            Box(Modifier.size(72.dp).background(Color.Black.copy(alpha = 0.55f), RoundedCornerShape(50)), contentAlignment = Alignment.Center) {
                Icon(Icons.Outlined.PlayArrow, stringResource(R.string.media_play), Modifier.size(48.dp), tint = Color.White)
            }
        }
    }
}

@Composable
private fun HeldCut(v: MusicVideoDto, c: ClipDto, busy: Boolean, actions: MusicVideoActions, onPlay: () -> Unit) {
    val media = LocalMachineMedia.current
    Card(Modifier.fillMaxWidth().testTag("held-${c.index}")) {
        Row(Modifier.padding(10.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Box(Modifier.width(120.dp).aspectRatio(16f / 9f).clip(RoundedCornerShape(8.dp)).background(Color.Black).clickable(onClick = onPlay), contentAlignment = Alignment.Center) {
                val loader = media.loader
                if (c.storyboardPath != null && loader != null) AsyncImage(model = media.model("api/music-video/${v.id}/storyboard/${c.index}?v=${v.updatedAt}"), contentDescription = null,
                    imageLoader = loader, contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize(), alpha = 0.7f)
                Icon(Icons.Outlined.PlayArrow, stringResource(R.string.media_play), tint = Color.White)
            }
            Column(Modifier.weight(1f)) {
                Text(tr("video.cutQuality.cut", "index" to c.index), style = MaterialTheme.typography.labelLarge)
                val reasons = c.review?.reasons.orEmpty().joinToString(" · ")
                Text(tr("video.clipReview.held", "reasons" to if (reasons.isNotEmpty()) tr("video.clipReview.reasons", "reasons" to reasons) else "") + " " + tr("video.cutQuality.heldUntilApproved"), style = MaterialTheme.typography.bodySmall)
                Row {
                    TextButton(onClick = { actions.keepCut(c.index) }, enabled = !busy) { Text(tr("video.clipReview.approve")) }
                    if (v.currentStage == "generating") TextButton(onClick = { actions.rerenderCut(c.index) }, enabled = !busy) { Text(tr("video.clipReview.rerender")) }
                }
            }
        }
    }
}

@Composable
private fun PlanHeader(v: MusicVideoDto) {
    var showTreatment by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().padding(top = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        HorizontalDivider()
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(tr("musicVideo.plan.title"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            Pill(tr("musicVideo.plan.cutCount", "count" to v.cutPlan.size), MaterialTheme.colorScheme.primary)
        }
        v.songAnalysis?.let { a ->
            val parts = listOfNotNull(
                a.tempoBpm?.let { tr("musicVideo.plan.bpm", "bpm" to Math.round(it)) },
                a.beatCount?.let { tr("musicVideo.plan.beats", "count" to it) },
                a.barCount?.takeIf { it > 0 }?.let { tr("musicVideo.plan.bars", "count" to it) },
            )
            if (parts.isNotEmpty()) Text(parts.joinToString(" · "), style = MaterialTheme.typography.bodySmall)
            val sections = a.sections.mapNotNull { it.label }
            if (sections.isNotEmpty()) Text(tr("musicVideo.plan.sections", "sections" to sections.joinToString(" → ")), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            v.planningMode?.let { Pill(tr("musicVideo.plan.dirChip", "mode" to it), MaterialTheme.colorScheme.onSurfaceVariant) }
            v.directorModel?.let { Pill(tr("musicVideo.plan.modelChip", "model" to it), MaterialTheme.colorScheme.onSurfaceVariant) }
            v.useLoraConsistency?.let { Pill(if (it) tr("musicVideo.plan.loraOn") else tr("musicVideo.plan.loraOff"), if (it) MaterialTheme.colorScheme.secondary else MaterialTheme.colorScheme.onSurfaceVariant) }
            v.keyframeModel?.let { Pill(tr("musicVideo.plan.keyframeChip", "model" to it), MaterialTheme.colorScheme.onSurfaceVariant) }
        }
        val treatment = v.userTreatment ?: v.directorTreatment
        Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(MaterialTheme.colorScheme.surfaceContainer).clickable { showTreatment = !showTreatment }.padding(12.dp)) {
            Text(if (v.userTreatment != null) tr("musicVideo.plan.yourStory") else tr("musicVideo.plan.treatmentTitle"), style = MaterialTheme.typography.labelLarge)
            Text(treatment ?: tr("musicVideo.plan.noTreatment"), style = MaterialTheme.typography.bodySmall, maxLines = if (showTreatment) Int.MAX_VALUE else 4, overflow = TextOverflow.Ellipsis)
            if (v.userTreatment != null && v.directorTreatment != null && showTreatment) {
                Text(tr("musicVideo.plan.directorTreatment"), Modifier.padding(top = 8.dp), style = MaterialTheme.typography.labelLarge)
                v.directorTreatment?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            }
        }
    }
}

@Composable
private fun CutCard(v: MusicVideoDto, index: Int, c: CutPlanDto, clip: ClipDto?, startOpen: Boolean = false, onPlay: () -> Unit) {
    val media = LocalMachineMedia.current
    var open by remember { mutableStateOf(startOpen) }
    val start = c.startS ?: c.start ?: 0.0
    val end = c.endS ?: c.end ?: 0.0
    val section = c.sectionLabel ?: c.section ?: tr("musicVideo.plan.unlabeled")
    val st = clip?.let { clipCellState(it, v.progress?.currentClip?.index) }
    Card(Modifier.fillMaxWidth().clickable { open = !open }.testTag("cut-$index")) {
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("#$index · ${clock(start)}–${clock(end)} · $section", Modifier.weight(1f), style = MaterialTheme.typography.labelLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                st?.let { Pill(tr("video.progress.cell.$it"), stateColor(it)) }
            }
            val loader = media.loader
            if (clip?.storyboardPath != null && loader != null) {
                Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(10.dp)).background(Color.Black).clickable(enabled = clip.status == "done", onClick = onPlay), contentAlignment = Alignment.Center) {
                    AsyncImage(model = media.model("api/music-video/${v.id}/storyboard/$index?v=${v.updatedAt}"), contentDescription = tr("musicVideo.plan.storyboardAlt", "index" to index),
                        imageLoader = loader, contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize())
                    if (clip.status == "done") Box(Modifier.size(52.dp).background(Color.Black.copy(alpha = 0.55f), RoundedCornerShape(50)), contentAlignment = Alignment.Center) {
                        Icon(Icons.Outlined.PlayArrow, stringResource(R.string.media_play), Modifier.size(34.dp), tint = Color.White)
                    }
                }
            } else if (clip?.status == "done") {
                OutlinedButton(onClick = onPlay) { Icon(Icons.Outlined.PlayArrow, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(stringResource(R.string.media_play)) }
            }
            c.sung?.takeIf { it.isNotBlank() }?.let { Text("“$it”", style = MaterialTheme.typography.bodySmall, fontStyle = FontStyle.Italic) }
            Text(clip?.prompt?.takeIf { it.isNotBlank() } ?: tr("musicVideo.plan.noPrompt"), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = if (open) Int.MAX_VALUE else 3, overflow = TextOverflow.Ellipsis)
            c.energy?.let { e -> if (open) Text(tr("musicVideo.plan.energy", "energy" to "%.2f".format(e)), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }
}

@Composable
private fun FullScreenPlayer(p: Playing, onClose: () -> Unit) {
    val media = LocalMachineMedia.current
    var chrome by remember { mutableStateOf(true) }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black).testTag("mvPlayer")) {
            MediaPlayer(media, media.url(p.path), p.version, audio = false, chrome = chrome, onChrome = { chrome = it }, controlsBottomPad = 32.dp)
            if (chrome) Row(Modifier.align(Alignment.TopStart).fillMaxWidth().statusBarsPadding().padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(p.title ?: tr("video.cutQuality.cut", "index" to p.cut), Modifier.weight(1f).padding(start = 8.dp), color = Color.White, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                IconButton(onClick = onClose, modifier = Modifier.background(Color.Black.copy(alpha = 0.45f), RoundedCornerShape(50))) {
                    Icon(Icons.Outlined.Close, tr("common.close"), tint = Color.White)
                }
            }
        }
    }
}
