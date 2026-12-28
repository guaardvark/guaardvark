package com.guaardvark.mobile.ui.jobs

import com.guaardvark.mobile.ui.theme.GxStatus
import androidx.compose.material.icons.outlined.Block
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.PauseCircle
import androidx.compose.material.icons.outlined.Schedule
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.background
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.text.format.DateUtils
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.guaardvark.mobile.jobs.jobFacts
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import com.guaardvark.mobile.ui.common.SearchField
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.jobs.JobKinds
import com.guaardvark.mobile.jobs.canFollow
import com.guaardvark.mobile.jobs.canRetry
import com.guaardvark.mobile.jobs.hideGpuClaimStandIns
import com.guaardvark.mobile.jobs.progressStrip
import com.guaardvark.mobile.jobs.GpuWait
import com.guaardvark.mobile.jobs.PlainProgress
import com.guaardvark.mobile.jobs.plainProgress
import com.guaardvark.mobile.jobs.sortJobsNewestFirst
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.snapshots.Snapshot
import com.guaardvark.mobile.jobs.filterJobs
import com.guaardvark.mobile.notify.FailureCause
import com.guaardvark.mobile.notify.failureCause
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.JobDto
import com.guaardvark.mobile.notify.machineTimeMs
import com.guaardvark.mobile.data.QueueState
import com.guaardvark.mobile.data.QueuedGenerationEntity
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SavedCopyBar
import com.guaardvark.mobile.ui.common.errorText
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

data class JobsActions(
    val scope: (JobsScope) -> Unit = {},
    val history: (Boolean) -> Unit = {},
    val status: (String) -> Unit = {},
    val search: (String) -> Unit = {},
    val select: (JobDto?) -> Unit = {},
    val cancel: (JobDto) -> Unit = {},
    val retry: (JobDto) -> Unit = {},
    val follow: (JobDto) -> Unit = {},
    val refresh: () -> Unit = {},
    val clearMessage: () -> Unit = {},
    val addKey: () -> Unit = {},
    val cancelQueued: (String) -> Unit = {},
    val sendQueuedAgain: (String) -> Unit = {},
    val dismissQueued: (String) -> Unit = {},
    val dismiss: (List<JobDto>) -> Unit = {},
    val undoDismiss: () -> Unit = {},
    val clearUndo: () -> Unit = {},
    /** Opens the screen that shows what a job made or did ([jobPlace]). */
    val open: (JobPlace) -> Unit = {},
)

/** Where the result of a job is seen. */
enum class JobPlace(val navKey: String) {
    MEDIA("navigation.items.media"),
    SELF_IMPROVEMENT("navigation.items.self-improvement"),
    MODELS_3D("navigation.items.image-to-3d"),
    AUTORESEARCH("navigation.items.autoresearch"),
    MUSIC_VIDEO("navigation.items.music-video"),
    FILM_CREW("navigation.items.film-crew"),
    TRAINING("navigation.items.training"),
    CAST("navigation.items.cast"),
    OUTREACH("navigation.items.outreach"),
}

/** The screen that shows a job's result: its pictures and videos once done, or the tool's own page. */
fun jobPlace(j: JobDto): JobPlace? {
    val type = (j.metadata?.get("process_type") as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
    // The machine files a 3D model with its picture jobs; Media does not list models.
    if (j.kind == "unified" && com.guaardvark.mobile.ui.create.ImageTo3dViewModel.isJob(j.title)) return JobPlace.MODELS_3D
    return when (j.kind) {
        "self_improvement" -> JobPlace.SELF_IMPROVEMENT
        "experiment" -> JobPlace.AUTORESEARCH
        "music_video" -> JobPlace.MUSIC_VIDEO
        "production" -> JobPlace.FILM_CREW
        "training" -> JobPlace.TRAINING
        "lora_train" -> JobPlace.CAST
        "outreach" -> JobPlace.OUTREACH
        "video_gen", "image_batch", "video_render" -> JobPlace.MEDIA.takeIf { j.status == "completed" }
        "unified" -> JobPlace.MEDIA.takeIf { j.status == "completed" && type in setOf("image_generation", "image_batch", "video_render", "video_gen", "upscale") }
        else -> null
    }
}

@Composable
fun JobsScreen(onAddKey: (String) -> Unit, showScopes: Boolean = true, onOpen: (JobPlace) -> Unit = {}, vm: JobsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    // Coming back to the screen reads the list again; while it shows, open jobs keep being read.
    LifecycleResumeEffect(vm) {
        vm.onResume()
        onPauseOrDispose { vm.onPause() }
    }
    val refused = tr("jobs.list.cancelRefused")
    val retried = tr("messages.batchVideo.retried", "batchId" to "{id}")
    JobsContent(state, JobsActions(
        scope = vm::setScope, history = vm::setHistory, status = { vm.toggleStatus(it) }, search = vm::setSearch,
        select = vm::select, cancel = { vm.cancel(it, refused) }, retry = { j -> vm.retry(j) { id -> retried.replace("{id}", id) } },
        follow = vm::follow, refresh = { vm.pull() }, clearMessage = vm::clearMessage,
        addKey = { state.machine?.let { onAddKey(it.id) } },
        cancelQueued = { vm.cancelQueued(it) }, sendQueuedAgain = { vm.sendQueuedAgain(it) }, dismissQueued = { vm.dismissQueued(it) },
        dismiss = { vm.dismiss(it) }, undoDismiss = { vm.undoDismiss() }, clearUndo = vm::clearUndo,
        open = { place -> vm.select(null); onOpen(place) },
    ), showScopes, refreshing)
}

/** The jobs list and detail, stateless, as JobsList.jsx shows them. */
@Composable
fun JobsContent(state: JobsUiState, actions: JobsActions, showScopes: Boolean = true, refreshing: Boolean = false) {
    val source = hideGpuClaimStandIns(if (state.history) state.historyRows else state.active)
        // A dismissed job that runs again (resumed or re-queued under the same id) shows again.
        .filterNot { it.id in state.dismissed && it.status in JobKinds.TERMINAL }
    // Work under way leads, newest first, then the rest newest first.
    val rows = sortJobsNewestFirst(filterJobs(source, state.statuses, state.search)).sortedBy { it.status in JobKinds.TERMINAL }
    Column(Modifier.fillMaxSize()) {
        if (showScopes) {
            FlowRow(Modifier.fillMaxWidth().padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                JobsScope.entries.forEach { s ->
                    FilterChip(state.scope == s, { actions.scope(s) }, label = {
                        Text(when (s) {
                            JobsScope.JOBS -> tr("navigation.items.jobs")
                            JobsScope.ACTIVITY -> tr("navigation.items.activity")
                            JobsScope.ALL -> stringResource(R.string.jobs_all_kinds)
                        })
                    })
                }
            }
        }
        val strip = progressStrip(state.running.values, state.active)
        if (strip.isNotEmpty()) {
            Column(Modifier.padding(horizontal = 12.dp).testTag("running"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                strip.forEach { line ->
                    val name = line.title?.let { workTitle(it) } ?: processKindName(line.type)
                    Text(if (line.count > 1) "$name \u00d7${line.count}" else name, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    plainDetail(PlainProgress(line.title, line.message, line.gpu, line.starting))?.let {
                        Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    line.progress?.let { LinearProgressIndicator({ (it / 100.0).toFloat() }, Modifier.fillMaxWidth()) }
                }
            }
        }
        // The first list is the machine's newest jobs in every state, so it is "Recent", not "Active".
        PrimaryTabRow(selectedTabIndex = if (state.history) 1 else 0, containerColor = MaterialTheme.colorScheme.background) {
            Tab(!state.history, { actions.history(false) }, text = { Text(stringResource(R.string.jobs_recent)) })
            Tab(state.history, { actions.history(true) }, text = { Text(stringResource(R.string.jobs_history)) })
        }
        FlowRow(Modifier.padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            val counts = source.groupingBy { it.status }.eachCount()
            JobKinds.STATUSES.filter { counts[it] != null || it in state.statuses }.forEach { s ->
                FilterChip(s in state.statuses, { actions.status(s) },
                    label = { Text(tr("jobs.list.statusChip", "status" to tr("jobs.status.$s"), "count" to (counts[s] ?: 0)).replaceFirstChar { it.titlecase() }) })
            }
        }
        // Dismiss all is offered once a status chip or a search narrows the list, acts on what it
        // shows, and never on a job still open.
        val dismissable = rows.filter { it.status in JobKinds.TERMINAL }
        if ((state.statuses.isNotEmpty() || state.search.isNotBlank()) && dismissable.isNotEmpty()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = { actions.dismiss(dismissable) }, modifier = Modifier.testTag("dismissAll")) {
                    Text(stringResource(R.string.jobs_dismiss_all, dismissable.size))
                }
            }
        }
        Row(Modifier.fillMaxWidth().padding(start = 12.dp, end = 4.dp, top = 2.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
            SearchField(state.search, actions.search, tr("jobs.list.searchPlaceholder"), Modifier.weight(1f))
            IconButton(onClick = actions.refresh) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
        }
        state.savedAt?.let { SavedCopyBar(it, actions.refresh) }
        state.error?.let { e ->
            Column(Modifier.padding(8.dp)) {
                if (e is GxError.Refused) RefusalNotice(e, actions.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = actions.clearMessage) { Text(tr("common.dismiss")) }
            }
        }
        state.undoable?.let { ids ->
            Row(Modifier.padding(horizontal = 8.dp).testTag("dismissedBar"), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.jobs_dismissed, ids.size), Modifier.weight(1f))
                TextButton(onClick = actions.undoDismiss, modifier = Modifier.testTag("undoDismiss")) { Text(tr("imageEdit.area.undo")) }
                TextButton(onClick = actions.clearUndo) { Text(tr("dialogs.shared.close")) }
            }
        }
        state.message?.let { m ->
            Row(Modifier.padding(horizontal = 8.dp)) {
                Text(m, Modifier.weight(1f).testTag("jobsMessage"))
                TextButton(onClick = actions.clearMessage) { Text(tr("common.dismiss")) }
            }
        }
        if (state.loading && !refreshing && rows.isEmpty()) CircularProgressIndicator(Modifier.padding(16.dp))
        val listState = rememberLazyListState()
        // A lazy list keeps its first visible row in place when rows arrive above it, so a job that
        // starts (or the machine's answer replacing the saved copy) would land above the screen.
        // While the list is at the top it stays there, and the new rows show. Only when the top row
        // changes: requested on every recomposition it cancelled a scroll the person had just begun
        // whenever a progress event redrew the screen.
        val topKey: Any? = if (state.queued.isNotEmpty() && !state.history) "queued" else rows.firstOrNull()?.id
        val shownTop = remember { arrayOfNulls<Any>(1) }
        if (topKey != shownTop[0]) {
            shownTop[0] = topKey
            if (Snapshot.withoutReadObservation { listState.firstVisibleItemIndex == 0 && listState.firstVisibleItemScrollOffset == 0 }) {
                listState.requestScrollToItem(0)
            }
        }
        RefreshBox(refreshing, actions.refresh, Modifier.weight(1f)) {
        LazyColumn(Modifier.fillMaxSize().testTag("jobsList"), state = listState, contentPadding = PaddingValues(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (state.queued.isNotEmpty() && !state.history) item(key = "queued") { QueuedList(state.queued, actions) }
            if (!state.loading && rows.isEmpty()) item {
                Text(if (state.history) tr("jobs.list.emptyHistory") else tr("jobs.list.emptyActive"), modifier = Modifier.padding(8.dp))
            }
            items(rows, key = { it.id }) { j -> JobRow(j, state.history, actions) { actions.select(j) } }
        }
        }
    }
    state.selected?.let { JobDetail(it, actions) }
}

@Composable
private fun JobRow(j: JobDto, history: Boolean, actions: JobsActions, onClick: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val ended = j.status == "failed" || j.status == "cancelled"
    Column(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.medium).background(colors.surfaceContainer)
            .clickable(onClick = onClick).padding(start = 12.dp, top = 12.dp, end = 12.dp, bottom = if (ended) 2.dp else 12.dp)
            .testTag("job-${j.id}"),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            StatusMark(j.status)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                // A progress-map row's label is the machine's progress line; it reads as the work's name and what it does.
                val plain = remember(j.label, j.metadata) { progressRowText(j) }
                Text(jobName(j, plain),
                    style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                plain?.let { plainDetail(it) }?.let { Text(it, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis) }
                val at = machineTimeMs(if (history) j.finishedAt else j.finishedAt ?: j.startedAt)
                Text(
                    listOfNotNull(
                        jobKindName(j), jobStatusText(j), durationText(j.durationS),
                        at?.takeIf { scheduledForMs(j) == null && !heldForLater(j) }?.let {
                            // A machine clock a little ahead of the phone's would otherwise read "in 1 min".
                            val now = System.currentTimeMillis()
                            DateUtils.getRelativeTimeSpanString(minOf(it, now), now, DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE).toString()
                        },
                    ).joinToString(" · "),
                    style = MaterialTheme.typography.labelMedium, color = colors.onSurfaceVariant,
                )
                j.progress?.takeIf { j.status == "running" || j.status == "pending" }?.let {
                    LinearProgressIndicator({ (it / 100.0).toFloat() }, Modifier.fillMaxWidth().padding(top = 4.dp))
                }
                j.errorMessage?.takeIf { it.isNotBlank() }?.let { ErrorLines(it, j.status == "failed") }
            }
        }
        if (ended) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                if (canRetry(j)) TextButton(onClick = { actions.retry(j) }) { Text(tr("videoGenerator.progress.retryBatch")) }
                TextButton(onClick = { actions.dismiss(listOf(j)) }, modifier = Modifier.testTag("dismissJob")) { Text(tr("common.dismiss")) }
            }
        }
    }
}

/**
 * A job's error as one plain sentence of cause, and under it the machine's text in one muted
 * line that opens in full on a tap. The second line is left out when it says nothing more.
 */
@Composable
private fun ErrorLines(raw: String, failed: Boolean) {
    val colors = MaterialTheme.colorScheme
    val cause = remember(raw) { failureCause(raw) } ?: return
    val sentence = when (cause) {
        FailureCause.ComfyUiNotRunning -> stringResource(R.string.failure_comfyui_not_running)
        FailureCause.RenderRequestRefused -> stringResource(R.string.failure_render_refused)
        FailureCause.OutOfGpuMemory -> stringResource(R.string.failure_gpu_memory)
        is FailureCause.Sentence -> cause.text
    }
    var expanded by rememberSaveable(raw) { mutableStateOf(false) }
    // A cause that is only the start of the machine's text would be read twice: show the text once, and all of it on a tap.
    val opensRaw = cause is FailureCause.Sentence && raw.trim().startsWith(sentence.removeSuffix("\u2026"))
    Text(if (opensRaw) raw.trim() else sentence, color = if (failed) colors.error else colors.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium,
        maxLines = if (opensRaw && expanded) Int.MAX_VALUE else 2, overflow = TextOverflow.Ellipsis,
        modifier = (if (opensRaw && raw.trim() != sentence) Modifier.fillMaxWidth().clickable { expanded = !expanded } else Modifier).testTag("jobCause"))
    if (!opensRaw && raw.trim() != sentence) {
        Text(
            raw.trim(), style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant,
            maxLines = if (expanded) Int.MAX_VALUE else 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.fillMaxWidth().clickable { expanded = !expanded }.testTag("jobErrorDetail"),
        )
    }
}

/** The job's state at a glance, before any text is read. */
@Composable
private fun StatusMark(status: String) {
    val colors = MaterialTheme.colorScheme
    val size = Modifier.size(22.dp)
    when (status) {
        "running" -> CircularProgressIndicator(size.padding(1.dp), strokeWidth = 2.dp)
        "pending" -> Icon(Icons.Outlined.Schedule, null, size, tint = GxStatus.working)
        "paused" -> Icon(Icons.Outlined.PauseCircle, null, size, tint = GxStatus.working)
        "completed" -> Icon(Icons.Outlined.CheckCircle, null, size, tint = GxStatus.ok)
        "failed" -> Icon(Icons.Outlined.ErrorOutline, null, size, tint = colors.error)
        else -> Icon(Icons.Outlined.Block, null, size, tint = colors.onSurfaceVariant)
    }
}

/** The backend's kind as words: "video_gen" reads "Video gen". */
internal fun jobKindLabel(kind: String): String = kind.replace('_', ' ').replaceFirstChar { it.titlecase() }

/**
 * A row the machine lists straight from its progress map (kind unified, or video_render), read as
 * [plainProgress]; null for every other row, whose label is already a name.
 */
internal fun progressRowText(j: JobDto): PlainProgress? {
    if (j.kind != "unified" && j.kind != "video_render") return null
    val additional = j.metadata?.get("additional_data") as? kotlinx.serialization.json.JsonObject
    val reason = (additional?.get("gpu_wait_reason") as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
    return plainProgress(j.label, reason)
}

/** What a job is called in a list: the name the work gave itself, its kind when a progress row has none, else its label. */
@Composable
internal fun jobName(j: JobDto, plain: PlainProgress?): String =
    plain?.title?.let { workTitle(it) } ?: plain?.let { processKindName(j.processType ?: j.kind) }
        // "Images: a field guide plate" under a line that already says Images.
        ?: j.title.removePrefix(jobKindName(j) + ": ")

private fun JobDto.metaText(key: String): String? = (metadata?.get(key) as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull

/** Held by the machine for the night shift or for a set time (job_registry's waiting mark), not waiting on other work. */
internal fun heldForLater(j: JobDto): Boolean = j.status == "pending" && (j.metadata?.get("waiting") as? JsonPrimitive)?.booleanOrNull == true

/**
 * When a task that has not started is set to run: a held task's due time, or a repeating task's
 * next run. Null for anything else, and once that time has passed.
 */
internal fun scheduledForMs(j: JobDto, now: Long = System.currentTimeMillis()): Long? {
    if (j.status != "pending") return null
    return machineTimeMs(j.metaText("due_date") ?: j.metaText("next_run_at"))?.takeIf { it > now }
}

/**
 * A job's state in words. A task held for a set time reads "Scheduled" with that time, and one held
 * for the night shift says so, since "pending" for a day looks stuck; everything else is the
 * machine's status word.
 */
@Composable
internal fun jobStatusText(j: JobDto): String {
    val at = scheduledForMs(j)
    if (at == null) return if (heldForLater(j)) tr("jobs.nightShift.title") else tr("jobs.status.${j.status}")
    val time = DateUtils.formatDateTime(LocalContext.current, at, DateUtils.FORMAT_SHOW_TIME or (if (DateUtils.isToday(at)) 0 else DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_ABBREV_MONTH))
    return tr("jobs.page.tiles.scheduled") + " · " + time
}

/** The process type a progress-map row carries in its metadata. */
private val JobDto.processType: String?
    get() = (metadata?.get("process_type") as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull

/** A kind of work in plain words, for a progress line or row that does not name itself: "Image", "Video". */
@Composable
internal fun processKindName(type: String): String = when (type) {
    "image_generation", "image_batch" -> tr("documents.page.kindLabel.image")
    "video_render", "video_gen" -> tr("jobs.nightShift.kind.video")
    "upscale" -> tr("jobs.nightShift.kind.upscale")
    "training" -> tr("jobs.nightShift.kind.model_training")
    "lora_train" -> tr("jobs.nightShift.kind.cast_lora")
    "outreach" -> tr("jobs.nightShift.kind.outreach")
    "music_video" -> tr("jobs.nightShift.kind.music_video")
    else -> "layout.progressFooter.types.$type".let { key -> tr(key).takeUnless { it == key } } ?: jobKindLabel(type)
}

/** The name a piece of work gave itself, in the phone's language where the app has it. */
@Composable
internal fun workTitle(title: String): String = when (title) {
    "3D model" -> stringResource(R.string.job_kind_3d)
    "Song" -> tr("jobs.nightShift.kind.music")
    "Upscale" -> tr("jobs.nightShift.kind.upscale")
    else -> title
}

/** What the work is doing, without the machine's ids: a wait for the card, the start, or its own line. */
@Composable
internal fun plainDetail(p: PlainProgress): String? = when (p.gpu) {
    GpuWait.HELD -> stringResource(R.string.jobs_waiting_gpu_held)
    GpuWait.WAITING -> listOfNotNull(stringResource(R.string.jobs_waiting_gpu), p.message).joinToString(": ")
    null -> p.message ?: if (p.starting) stringResource(R.string.jobs_starting) else null
}

/** A job's kind in the web UI's words where it has them (its scheduler's kind names), else [jobKindLabel]. */
@Composable
internal fun jobKindName(j: JobDto): String = when (j.kind) {
    "unified" -> processKindName(j.processType ?: "processing")
    "video_gen" -> tr("jobs.nightShift.kind.video")
    "image_batch" -> if ((j.metadata?.get("batch_kind") as? JsonPrimitive)?.contentOrNull == "infographic") tr("jobs.nightShift.kind.infographic") else tr("jobs.nightShift.kind.images")
    "music_video" -> tr("jobs.nightShift.kind.music_video")
    "training" -> tr("jobs.nightShift.kind.model_training")
    "lora_train" -> tr("jobs.nightShift.kind.cast_lora")
    "outreach" -> tr("jobs.nightShift.kind.outreach")
    "website" -> tr("jobs.nightShift.kind.website")
    "self_improvement" -> tr("jobs.kinds.selfImprovement")
    else -> jobKindLabel(j.kind)
}

/** A machine timestamp in the phone's own time zone and format; the text as sent when it cannot be read. */
internal fun localTime(iso: String): String = machineTimeMs(iso)?.let { ms ->
    DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM).format(Instant.ofEpochMilli(ms).atZone(ZoneId.systemDefault()))
} ?: iso

/** A machine timestamp as a short date and time in the phone's zone; for lists with little room. */
internal fun localShortTime(iso: String): String = machineTimeMs(iso)?.let { ms ->
    DateTimeFormatter.ofLocalizedDateTime(FormatStyle.SHORT).format(Instant.ofEpochMilli(ms).atZone(ZoneId.systemDefault()))
} ?: iso.take(16).replace('T', ' ')

/** A machine timestamp's date in the phone's zone. */
internal fun localDate(iso: String): String = machineTimeMs(iso)?.let { ms ->
    DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM).format(Instant.ofEpochMilli(ms).atZone(ZoneId.systemDefault()))
} ?: iso.take(10)

@Composable
private fun durationText(s: Double?): String? {
    s ?: return null
    val total = s.toLong()
    return when {
        total >= 36_000 -> tr("jobs.duration.hours", "hours" to (total + 1800) / 3600)
        total >= 3600 -> tr("jobs.duration.hours", "hours" to "%.1f".format(total / 3600.0))
        total >= 60 -> tr("jobs.duration.minutesSeconds", "minutes" to total / 60, "seconds" to total % 60)
        else -> tr("jobs.duration.seconds", "seconds" to total)
    }
}

/**
 * A job opened from the list: its name, how it ended (or how far it is), what it did, and the one
 * next step that fits (open its result, cancel, retry, follow). The machine's ids, model and times
 * sit under Details with Copy details, for a bug report; they are not what a person reads first.
 */
@Composable
private fun JobDetail(j: JobDto, actions: JobsActions) {
    val context = LocalContext.current
    val colors = MaterialTheme.colorScheme
    val facts = jobFacts(j)
    val place = jobPlace(j)
    var more by rememberSaveable(j.id) { mutableStateOf(false) }
    val plain = remember(j.label, j.metadata) { progressRowText(j) }
    val name = jobName(j, plain)
    val elapsed = if (j.durationS == null && j.status == "running") {
        machineTimeMs(j.startedAt)?.let { (System.currentTimeMillis() - it).coerceAtLeast(0) / 1000.0 }
    } else null
    val time = durationText(j.durationS ?: elapsed)
    val at = machineTimeMs(j.finishedAt ?: j.startedAt)?.let { localShortTime(j.finishedAt ?: j.startedAt!!) }
    // Everything a bug report wants, in one place, as the machine sent it.
    val fields = buildList {
        add(tr("jobs.list.kind") to jobKindName(j))
        add(tr("jobs.list.status") to tr("jobs.status.${j.status}").replaceFirstChar { it.titlecase() })
        facts.model?.let { add(tr("jobs.jobEditor.model") to it) }
        siTrigger(j)?.let { add(stringResource(R.string.jobs_detail_trigger) to it) }
        j.startedAt?.let { add(tr("jobs.list.started") to localTime(it)) }
        j.finishedAt?.let { add(tr("jobs.list.finished") to localTime(it)) }
        durationText(j.durationS)?.let { add(tr("jobs.list.duration") to it) }
        add(tr("jobs.detail.id") to j.id)
    }
    val errorLabel = tr("jobs.detail.error")
    val labelWord = tr("jobs.list.label")
    AlertDialog(
        onDismissRequest = { actions.select(null) },
        title = { Text(name, maxLines = 3, overflow = TextOverflow.Ellipsis) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()).testTag("jobDetail"), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    StatusMark(j.status)
                    Text(
                        listOfNotNull(jobStatusText(j).replaceFirstChar { it.titlecase() }, time, at.takeIf { scheduledForMs(j) == null && !heldForLater(j) }).joinToString(" · "),
                        style = MaterialTheme.typography.bodyMedium, modifier = Modifier.testTag("jobOutcome"),
                    )
                }
                // How far it is, while it runs.
                if (j.status !in JobKinds.TERMINAL) {
                    j.progress?.let { LinearProgressIndicator({ (it / 100.0).toFloat() }, Modifier.fillMaxWidth()) }
                    plain?.let { plainDetail(it) }?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                    facts.stage?.let { Text(it.replace('_', ' ').replaceFirstChar { c -> c.titlecase() }, style = MaterialTheme.typography.bodyMedium) }
                    facts.queuePosition?.let { Text(stringResource(R.string.jobs_detail_place_in_line) + ": " + it, style = MaterialTheme.typography.bodyMedium) }
                    facts.waitReason?.let { Text(tr("jobs.queue.waitingForGpu") + ": " + it, style = MaterialTheme.typography.bodyMedium) }
                }
                // What it did.
                facts.total?.let { total ->
                    val done = stringResource(R.string.jobs_detail_items_done, facts.done ?: 0, total)
                    val failed = facts.failed?.let { stringResource(R.string.jobs_detail_items_failed, it) }
                    Text(listOfNotNull(done, failed).joinToString(" · "), style = MaterialTheme.typography.bodyMedium)
                }
                SelfImprovementOutcome(j)
                j.errorMessage?.takeIf { it.isNotBlank() }?.let { ErrorLines(it, j.status == "failed") }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (j.cancellable) Button(onClick = { actions.cancel(j) }, modifier = Modifier.testTag("cancelJob")) { Text(tr("jobs.list.cancelJob")) }
                    if (canRetry(j)) OutlinedButton(onClick = { actions.retry(j) }) { Text(tr("videoGenerator.progress.retryBatch")) }
                    if (canFollow(j)) OutlinedButton(onClick = { actions.follow(j) }) { Text(stringResource(R.string.jobs_follow)) }
                }
                if (canFollow(j)) Text(stringResource(R.string.jobs_follow_help), style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                Text(
                    (if (more) "▾ " else "▸ ") + stringResource(R.string.media_details),
                    style = MaterialTheme.typography.labelMedium, color = colors.onSurfaceVariant,
                    modifier = Modifier.clickable { more = !more }.padding(vertical = 6.dp).testTag("jobMore"),
                )
                if (more) {
                    SelectionContainer {
                        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) { fields.forEach { (label, value) -> Field(label, value) } }
                    }
                    // The copy carries the machine's metadata as sent, for a bug report or a question about the job.
                    TextButton(onClick = {
                        val text = (listOf(labelWord + ": " + j.label.ifEmpty { j.id }) + fields.map { (label, value) -> "$label: $value" } +
                            listOfNotNull(j.errorMessage?.let { "$errorLabel: $it" }, j.metadata?.takeIf { it.isNotEmpty() }?.let { "metadata: $it" }))
                            .joinToString("\n")
                        (context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager)?.setPrimaryClip(ClipData.newPlainText("job", text))
                    }, modifier = Modifier.testTag("copyJob")) { Text(stringResource(R.string.jobs_detail_copy)) }
                }
            }
        },
        confirmButton = {
            if (place != null) {
                Button(onClick = { actions.open(place) }, modifier = Modifier.testTag("openJobPlace")) {
                    Text(stringResource(R.string.jobs_open_place, tr(place.navKey)))
                }
            } else TextButton(onClick = { actions.select(null) }) { Text(tr("dialogs.shared.close")) }
        },
        dismissButton = if (place != null) {
            { TextButton(onClick = { actions.select(null) }) { Text(tr("dialogs.shared.close")) } }
        } else null,
    )
}

/** Why a self-improvement run ran, in words; null for other jobs. */
@Composable
private fun siTrigger(j: JobDto): String? {
    if (j.kind != "self_improvement") return null
    return when ((j.metadata?.get("trigger") as? JsonPrimitive)?.contentOrNull) {
        "scheduled" -> stringResource(R.string.si_trigger_scheduled)
        "reactive" -> stringResource(R.string.si_trigger_reactive)
        "directed" -> stringResource(R.string.si_trigger_directed)
        "family_learning" -> stringResource(R.string.si_trigger_family)
        null -> null
        else -> (j.metadata?.get("trigger") as? JsonPrimitive)?.contentOrNull
    }
}

/**
 * A self-improvement run's result: the fixes it staged for review and the files they touch, or
 * that it found nothing to fix. A machine from before the run record carried these says nothing.
 */
@Composable
private fun SelfImprovementOutcome(j: JobDto) {
    if (j.kind != "self_improvement" || j.status != "completed") return
    val m = j.metadata ?: return
    val staged = (m["fixes_staged"] as? JsonPrimitive)?.contentOrNull?.toIntOrNull() ?: return
    val files = (m["changed_files"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
    Column(Modifier.testTag("siOutcome"), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(
            if (staged == 0) stringResource(R.string.si_nothing_to_fix)
            else androidx.compose.ui.res.pluralStringResource(R.plurals.si_fixes_staged, staged, staged),
            style = MaterialTheme.typography.bodyMedium,
        )
        files.take(5).forEach { Text(it.substringAfterLast('/'), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis) }
    }
}

@Composable
private fun Field(label: String, value: String) {
    Column {
        Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value, style = MaterialTheme.typography.bodyMedium)
    }
}

/** Generations waiting for the machine, with what the person can do for each state. */
@Composable
private fun QueuedList(rows: List<QueuedGenerationEntity>, actions: JobsActions) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp).testTag("queued"), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(stringResource(R.string.queue_title), style = MaterialTheme.typography.titleSmall)
        rows.forEach { q ->
            Column(Modifier.fillMaxWidth().testTag("queued-${q.id}")) {
                Text(q.summary, maxLines = 2, style = MaterialTheme.typography.bodyMedium)
                val state = q.queueState
                Text(
                    when (state) {
                        QueueState.QUEUED -> stringResource(R.string.queue_waiting)
                        QueueState.SENDING -> stringResource(R.string.queue_sending)
                        QueueState.SENT -> stringResource(R.string.queue_sent)
                        QueueState.UNKNOWN -> stringResource(R.string.queue_unknown)
                        QueueState.FAILED -> stringResource(R.string.queue_failed, q.detail.orEmpty())
                        QueueState.CANCELLED -> ""
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = if (state == QueueState.UNKNOWN || state == QueueState.FAILED) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Row {
                    when (state) {
                        QueueState.QUEUED -> TextButton(onClick = { actions.cancelQueued(q.id) }, modifier = Modifier.testTag("queueCancel")) { Text(tr("common.cancel")) }
                        QueueState.UNKNOWN -> {
                            TextButton(onClick = { actions.sendQueuedAgain(q.id) }, modifier = Modifier.testTag("queueSendAgain")) { Text(stringResource(R.string.queue_send_again)) }
                            TextButton(onClick = { actions.dismissQueued(q.id) }, modifier = Modifier.testTag("queueDiscard")) { Text(stringResource(R.string.queue_discard)) }
                        }
                        QueueState.SENT, QueueState.FAILED -> TextButton(onClick = { actions.dismissQueued(q.id) }) { Text(tr("common.dismiss")) }
                        else -> {}
                    }
                }
            }
            HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
        }
    }
}
