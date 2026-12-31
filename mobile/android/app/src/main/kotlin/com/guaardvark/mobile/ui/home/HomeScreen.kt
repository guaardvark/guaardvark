package com.guaardvark.mobile.ui.home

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
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.material.icons.outlined.BrokenImage
import androidx.compose.material.icons.filled.PlayCircle
import androidx.compose.material.icons.outlined.CloudOff
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.TextButton
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.isDemo
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.jobs.JobKinds
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.JobDto
import com.guaardvark.mobile.net.kindOf
import com.guaardvark.mobile.net.thumbnailPath
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.ui.gallery.MediaActionBar
import com.guaardvark.mobile.ui.gallery.rememberMediaActions
import com.guaardvark.mobile.ui.jobs.jobKindName
import com.guaardvark.mobile.ui.jobs.plainDetail
import com.guaardvark.mobile.ui.jobs.jobName
import com.guaardvark.mobile.ui.jobs.jobStatusText
import com.guaardvark.mobile.ui.jobs.progressRowText
import com.guaardvark.mobile.jobs.TERMINAL_PROCESS_STATUSES
import com.guaardvark.mobile.jobs.parseProgressEvent
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.produceState
import androidx.compose.runtime.snapshots.Snapshot
import androidx.lifecycle.compose.LifecycleResumeEffect
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import org.json.JSONObject
import com.guaardvark.mobile.jobs.hideGpuClaimStandIns
import com.guaardvark.mobile.notify.machineTimeMs
import com.guaardvark.mobile.data.AwayRetry
import com.guaardvark.mobile.data.Lists
import com.guaardvark.mobile.data.SavedLists
import com.guaardvark.mobile.data.isAway
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SavedCopyBar
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import com.guaardvark.mobile.ui.shell.GxLogo
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import javax.inject.Inject

/** One post on Home: something the machine made, or work it is doing or could not finish. */
sealed interface FeedItem {
    val key: String
    val at: Long?

    data class Made(val file: FileDto, override val at: Long?) : FeedItem {
        override val key get() = "file-${file.id}"
    }

    data class Work(val job: JobDto, override val at: Long?) : FeedItem {
        override val key get() = "job-${job.id}"
    }
}

data class HomeUiState(
    val machine: SavedMachine? = null,
    val checked: Boolean = false,
    val items: List<FeedItem> = emptyList(),
    val loading: Boolean = false,
    val error: GxError? = null,
    /** Set while the feed on screen is the saved copy because the machine did not answer. */
    val savedAt: Long? = null,
)

/**
 * Long work whose finish is news even though it leaves no media file. Everything else
 * that finished well is either on Home as the file it made or routine (an outreach
 * pass, an index run) and stays in Activity.
 */
private val LONG_WORK = setOf("training", "lora_train", "production")

/**
 * Home's feed: the newest media from the library (the Media page's read) with the
 * jobs worth seeing: work under way first, then newest first. Running, waiting and
 * failed jobs always show; of the finished ones only [LONG_WORK].
 */
fun buildFeed(files: List<FileDto>, jobs: List<JobDto>): List<FeedItem> {
    val made = files.map { FeedItem.Made(it, machineTimeMs(it.uploadedAt)) }
    val work = hideGpuClaimStandIns(jobs).filter { j -> j.status != "completed" && j.status != "cancelled" || j.kind in LONG_WORK && j.status == "completed" }.map { FeedItem.Work(it, machineTimeMs(it.finishedAt ?: it.startedAt)) }
    return (made + work).sortedWith(
        compareByDescending<FeedItem> { (it as? FeedItem.Work)?.job?.status in setOf("running", "pending") }
            .thenByDescending { it.at ?: 0L },
    )
}

@HiltViewModel
class HomeViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
    private val saved: SavedLists,
    private val away: AwayRetry,
    private val viewerRequest: com.guaardvark.mobile.ui.gallery.ViewerRequest,
    private val demo: com.guaardvark.mobile.data.DemoMode,
) : ViewModel() {
    fun tryDemo() = viewModelScope.launch { demo.enter() }

    private val _state = MutableStateFlow(HomeUiState())
    val state: StateFlow<HomeUiState> = _state.asStateFlow()

    private var loading: Job? = null
    private var poll: Job? = null
    private var live: Job? = null
    private var soon: Job? = null
    private var resumed = false

    init {
        viewModelScope.launch {
            combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }
                .distinctUntilChanged { a, b -> a?.id == b?.id }
                .collect { m ->
                    val files = m?.let { saved.load(it.id, Lists.HOME_FILES, FileDto.serializer()) }
                    val jobs = m?.let { saved.load(it.id, Lists.HOME_JOBS, JobDto.serializer()) }
                    _state.update {
                        it.copy(machine = m, checked = true, error = null, savedAt = null,
                            items = buildFeed(files?.items.orEmpty(), jobs?.items.orEmpty()))
                    }
                    // A read still out belongs to the machine shown before.
                    loading?.cancel()
                    refresh()
                    if (resumed) listen()
                }
        }
        away.retryWhileAway(viewModelScope, { _state.value.savedAt != null }) { refresh().join() }
    }

    /**
     * Home is on show. Home stays at the bottom of the back stack for the life of the app, so its
     * first read would otherwise be the only one: coming back reads the feed again, and while it
     * shows it is read again every few seconds while a job on it is open (image batches and music
     * videos send no job:event, so their end is only seen by asking) and now and then otherwise,
     * for work started elsewhere. The machine's job events and progress starts and ends ask sooner.
     */
    fun onResume() {
        resumed = true
        refresh()
        poll?.cancel()
        poll = viewModelScope.launch {
            while (true) {
                val open = _state.value.items.any { it is FeedItem.Work && it.job.status !in JobKinds.TERMINAL }
                delay(if (open) OPEN_POLL_MS else IDLE_POLL_MS)
                val s = _state.value
                if (s.savedAt == null && s.error == null) refresh().join()
            }
        }
        listen()
    }

    fun onPause() {
        resumed = false
        poll?.cancel()
        live?.cancel()
        soon?.cancel()
    }

    private fun listen() {
        live?.cancel()
        val m = _state.value.machine ?: return
        val socket = connections.socket(m)
        live = viewModelScope.launch {
            socket.connect()
            socket.emitSticky("jobs:all", "subscribe", JSONObject().put("job_id", "jobs:all"))
            socket.emitSticky("global_progress", "subscribe", JSONObject().put("job_id", "global_progress"))
            launch { socket.on("job:event").collect { refreshSoon() } }
            launch {
                socket.on("job_progress").collect { arg ->
                    val p = (arg as? JSONObject)?.toString()?.let(::parseProgressEvent) ?: return@collect
                    // Steps arrive several a second during a render; only a start or an end changes the feed.
                    if (p.status == "start" || p.status in TERMINAL_PROCESS_STATUSES) refreshSoon()
                }
            }
        }
    }

    /** One read for a burst of events, shortly after the first. */
    private fun refreshSoon() {
        if (soon?.isActive == true) return
        soon = viewModelScope.launch { delay(EVENT_DELAY_MS); refresh().join() }
    }

    /** Media opens on this item instead of on its grid. */
    fun openInMedia(f: FileDto) = viewerRequest.ask(f)

    fun client(): GxClient? = _state.value.machine?.let { connections.client(it) }

    /**
     * Refreshes the feed behind what is shown; [pulled] shows the pull indicator. A read already
     * under way answers a timed one; a pull starts afresh.
     */
    fun refresh(pulled: Boolean = false): Job {
        loading?.takeIf { it.isActive }?.let { running -> if (!pulled) return running else running.cancel() }
        return read(pulled).also { loading = it }
    }

    private fun read(pulled: Boolean) = viewModelScope.launch {
        val m = _state.value.machine ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(loading = pulled || it.items.isEmpty()) }
        val files = saved.refresh(m.id, Lists.HOME_FILES, FileDto.serializer()) {
            c.on(c.library, "/api/files/browse") {
                browse(path = "/", fields = "media", recursive = "1", mediaOnly = "1", sortBy = "date", sortDir = "desc", limit = 30)
            }.data?.documents.orEmpty()
        }
        val e = files.exceptionOrNull() as? GxError
        if (e != null) {
            _state.update { s ->
                if (e.isAway() && s.items.isNotEmpty()) s.copy(loading = false, error = null, savedAt = savedAt(m.id))
                else s.copy(loading = false, error = e)
            }
            return@launch
        }
        // Without a fresh answer, a saved job still open may have ended long ago; only its failure is kept.
        val jobs = saved.refresh(m.id, Lists.HOME_JOBS, JobDto.serializer()) { c.on(c.ops, "/api/jobs/") { jobs(limit = 30) }.jobs }
            .getOrElse { saved.load(m.id, Lists.HOME_JOBS, JobDto.serializer())?.items.orEmpty().filter { it.status == "failed" } }
        _state.update { it.copy(items = buildFeed(files.getOrThrow(), jobs), loading = false, error = null, savedAt = null) }
    }

    private suspend fun savedAt(machineId: String): Long? = saved.load(machineId, Lists.HOME_FILES, FileDto.serializer())?.savedAt

    companion object {
        /** While a job on the feed is open: a finished picture shows within seconds. */
        const val OPEN_POLL_MS = 4_000L
        /** Otherwise: work started from the web UI or another phone shows without a pull. */
        const val IDLE_POLL_MS = 15_000L
        const val EVENT_DELAY_MS = 1_000L
    }
}

@Composable
fun HomeScreen(
    onAddMachine: () -> Unit,
    onAddKey: (String) -> Unit,
    onOpenMedia: () -> Unit,
    onOpenJobs: () -> Unit,
    onStartChat: () -> Unit,
    onMakePicture: () -> Unit,
    vm: HomeViewModel = hiltViewModel(),
) {
    val state by vm.state.collectAsStateWithLifecycle()
    LifecycleResumeEffect(vm) {
        vm.onResume()
        onPauseOrDispose { vm.onPause() }
    }
    // "3m" on a post would otherwise stay "3m" for as long as the screen shows.
    val now by produceState(System.currentTimeMillis()) {
        while (true) {
            delay(30_000)
            value = System.currentTimeMillis()
        }
    }
    val media = rememberMachineMedia(state.machine?.id, state.machine?.let { vm.client() })
    CompositionLocalProvider(LocalMachineMedia provides media) {
        HomeContent(
            state, now,
            HomeActions(
                addMachine = onAddMachine, tryDemo = { vm.tryDemo() }, addKey = onAddKey,
                openMedia = { vm.openInMedia(it); onOpenMedia() }, openJobs = onOpenJobs, refresh = { vm.refresh(pulled = true) },
                startChat = onStartChat, makePicture = onMakePicture,
            ),
        )
    }
}

data class HomeActions(
    val addMachine: () -> Unit = {},
    val tryDemo: () -> Unit = {},
    val addKey: (String) -> Unit = {},
    val openMedia: (FileDto) -> Unit = {},
    val openJobs: () -> Unit = {},
    val refresh: () -> Unit = {},
    val startChat: () -> Unit = {},
    val makePicture: () -> Unit = {},
)

/** Home from its state alone; [now] is the time the posts' ages are counted from. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeContent(state: HomeUiState, now: Long, actions: HomeActions) {
    if (state.checked && state.machine == null) {
        Welcome(onAddMachine = actions.addMachine, onTryDemo = actions.tryDemo)
        return
    }
    PullToRefreshBox(state.loading, actions.refresh, Modifier.fillMaxSize()) {
        when {
            state.items.isNotEmpty() -> {
                val listState = rememberLazyListState()
                // A lazy list keeps its first visible post in place when posts arrive above it, so a
                // new picture would land above the screen and Home would look unchanged. While the
                // feed is at the top it stays there, and the new post shows.
                if (Snapshot.withoutReadObservation { listState.firstVisibleItemIndex == 0 && listState.firstVisibleItemScrollOffset == 0 }) {
                    listState.requestScrollToItem(0)
                }
                LazyColumn(Modifier.fillMaxSize().testTag("homeFeed"), state = listState) {
                    state.savedAt?.let { at -> item { SavedCopyBar(at, actions.refresh) } }
                    state.error?.let { e -> item { HomeError(e, state.machine, actions.addKey) } }
                    if (state.machine?.isDemo == false) item { RateCard() }
                    items(state.items, key = { it.key }) { item ->
                        when (item) {
                            is FeedItem.Made -> MadePost(item, now) { actions.openMedia(item.file) }
                            is FeedItem.Work -> WorkPost(item, now, actions.openJobs)
                        }
                        HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
                    }
                }
            }
            state.error != null -> LazyColumn(Modifier.fillMaxSize()) {
                item {
                    val e = state.error!!
                    // Away from the machine is an ordinary state, not a fault: say it calmly and offer the way back.
                    if (e.isAway()) Message(
                        stringResource(R.string.home_away_title, state.machine?.name.orEmpty()), stringResource(R.string.home_away_body),
                        icon = Icons.Outlined.CloudOff,
                    ) { Button(onClick = actions.refresh, modifier = Modifier.testTag("homeRetry")) { Text(tr("common.retry")) } }
                    else HomeError(e, state.machine, actions.addKey)
                }
            }
            !state.loading -> LazyColumn(Modifier.fillMaxSize()) {
                item {
                    Message(stringResource(R.string.home_empty_title), stringResource(R.string.home_empty_body)) {
                        Button(onClick = actions.startChat, modifier = Modifier.testTag("homeStartChat")) { Text(stringResource(R.string.home_start_chat)) }
                        OutlinedButton(onClick = actions.makePicture, modifier = Modifier.testTag("homeMakePicture")) { Text(stringResource(R.string.home_make_picture)) }
                    }
                }
            }
        }
    }
}

@Composable
private fun HomeError(e: GxError, machine: SavedMachine?, onAddKey: (String) -> Unit) {
    if (e is GxError.Refused) RefusalNotice(e, { machine?.let { onAddKey(it.id) } }, Modifier.padding(16.dp))
    else Text(errorText(e), color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(16.dp))
}

/** The first screen of a phone with no machine: what the app is, the two ways in, and where Guaardvark comes from. */
@Composable
private fun Welcome(onAddMachine: () -> Unit, onTryDemo: () -> Unit) {
    val context = LocalContext.current
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 32.dp, vertical = 24.dp).testTag("welcome"),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically),
    ) {
        GxLogo(96.dp)
        Spacer(Modifier.height(4.dp))
        Text(stringResource(R.string.home_no_machine_title), fontWeight = FontWeight.Bold, fontSize = 24.sp, lineHeight = 30.sp, textAlign = TextAlign.Center)
        Text(stringResource(R.string.home_no_machine_body), color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
        Spacer(Modifier.height(8.dp))
        Button(onClick = onAddMachine, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp)) { Text(stringResource(R.string.machine_add)) }
        OutlinedButton(onClick = onTryDemo, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp).testTag("tryDemo")) {
            Text(stringResource(R.string.demo_try))
        }
        Spacer(Modifier.height(8.dp))
        Text(stringResource(R.string.welcome_get_body), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
        Text(stringResource(R.string.get_needs), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
        TextButton(onClick = { sendInstallLink(context) }, modifier = Modifier.testTag("sendInstallLink")) { Text(stringResource(R.string.get_send)) }
        TextButton(onClick = { openGuaardvarkSite(context) }) { Text(stringResource(R.string.welcome_get_link)) }
    }
}

@Composable
private fun Message(title: String, body: String, icon: androidx.compose.ui.graphics.vector.ImageVector? = null, action: @Composable () -> Unit = {}) {
    Column(
        Modifier.fillMaxWidth().padding(32.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Spacer(Modifier.height(60.dp))
        icon?.let { Icon(it, null, Modifier.size(44.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant) }
        Text(title, fontWeight = FontWeight.Bold, fontSize = 22.sp, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
        Text(body, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
        action()
    }
}

@Composable
private fun Post(title: String, at: Long?, now: Long, onClick: () -> Unit, modifier: Modifier = Modifier, body: @Composable () -> Unit) {
    Row(modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 14.dp, vertical = 12.dp)) {
        GxLogo(18.dp, Modifier.padding(top = 1.dp))
        Spacer(Modifier.width(8.dp))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(5.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, fontWeight = FontWeight.Bold, fontSize = 15.sp, maxLines = 1)
                ago(at, now)?.let { Text(" · $it", color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 15.sp, maxLines = 1) }
            }
            body()
        }
    }
}

@Composable
private fun MadePost(item: FeedItem.Made, now: Long, onClick: () -> Unit) {
    val f = item.file
    val kind = kindOf(f)
    val text = f.prompt?.takeIf { it.isNotBlank() } ?: f.title?.takeIf { it.isNotBlank() } ?: f.filename
    val media = LocalMachineMedia.current
    val label = when (kind) {
        "video" -> tr("documents.page.kindLabel.video")
        "audio" -> tr("navigation.items.audio").takeIf { it != "navigation.items.audio" } ?: "Audio"
        else -> tr("documents.page.kindLabel.image")
    }
    Post(label, item.at, now, onClick, Modifier.testTag("post-${f.filename}")) {
        Text(text, maxLines = 4, overflow = TextOverflow.Ellipsis, fontSize = 15.sp)
        if ((kind == "image" || kind == "video") && media.loader != null) {
            val ratio = remember(f.width, f.height) {
                val w = f.width?.toFloat()
                val h = f.height?.toFloat()
                if (w != null && h != null && h > 0f) (w / h).coerceIn(0.75f, 1.9f) else 1.5f
            }
            Box(
                Modifier.fillMaxWidth().aspectRatio(ratio).clip(RoundedCornerShape(14.dp))
                    .border(0.5.dp, MaterialTheme.colorScheme.outlineVariant, RoundedCornerShape(14.dp))
                    .background(MaterialTheme.colorScheme.surfaceContainer),
            ) {
                var missing by remember(f.intId) { mutableStateOf(false) }
                AsyncImage(
                    model = media.model(thumbnailPath(f, 640)), contentDescription = null, imageLoader = media.loader,
                    contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize(),
                    onState = { missing = it is coil3.compose.AsyncImagePainter.State.Error },
                )
                // The machine lists the file but could not send a picture of it (the file is gone, or not a picture).
                if (missing) Icon(Icons.Outlined.BrokenImage, null, Modifier.align(Alignment.Center).size(40.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                else if (kind == "video") Icon(Icons.Default.PlayCircle, null, Modifier.align(Alignment.Center).size(46.dp), tint = Color.White)
            }
        } else if (kind == "audio") {
            Row(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(MaterialTheme.colorScheme.surfaceContainer).padding(14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Default.PlayCircle, null, Modifier.size(30.dp))
                Spacer(Modifier.width(10.dp))
                Icon(Icons.Outlined.GraphicEq, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.weight(1f))
                f.durationS?.let { d ->
                    Text("%d:%02d".format(d.toLong() / 60, d.toLong() % 60), color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 14.sp)
                }
            }
        }
        // The same actions as under media in Chat and in the Media viewer.
        MediaActionBar(rememberMediaActions(kind, f.intId?.let { downloadPath(it) }, f.filename, f.prompt))
    }
}

@Composable
private fun WorkPost(item: FeedItem.Work, now: Long, onClick: () -> Unit) {
    val j = item.job
    Post(jobKindName(j), item.at, now, onClick) {
        // The same words as the row on the Jobs screen: the work's name, then what it is doing without the machine's ids.
        val plain = remember(j.label, j.metadata) { progressRowText(j) }
        Text(jobName(j, plain), maxLines = 3, overflow = TextOverflow.Ellipsis, fontSize = 15.sp)
        plain?.let { plainDetail(it) }?.let { Text(it, maxLines = 2, overflow = TextOverflow.Ellipsis, fontSize = 14.sp) }
        Text(jobStatusText(j).replaceFirstChar { it.titlecase() }, color = if (j.status == "failed") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 14.sp)
        j.errorMessage?.let { Text(it, color = MaterialTheme.colorScheme.error, fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis) }
        if (j.status !in JobKinds.TERMINAL) {
            val p = j.progress
            // A bar that moves says work is happening; a job still waiting its turn shows none.
            if (p != null) LinearProgressIndicator({ (p / 100.0).toFloat() }, Modifier.fillMaxWidth()) else if (j.status == "running") LinearProgressIndicator(Modifier.fillMaxWidth())
        }
    }
}

/** How long ago, in the fewest characters; a date once it is more than a week old. */
@Composable
private fun ago(at: Long?, nowMs: Long): String? {
    at ?: return null
    val now = stringResource(R.string.time_now)
    val seconds = (nowMs - at) / 1000
    return when {
        seconds < 60 -> now
        seconds < 3600 -> "${seconds / 60}m"
        seconds < 86_400 -> "${seconds / 3600}h"
        seconds < 7 * 86_400 -> "${seconds / 86_400}d"
        else -> DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM).format(Instant.ofEpochMilli(at).atZone(ZoneId.systemDefault()))
    }
}
