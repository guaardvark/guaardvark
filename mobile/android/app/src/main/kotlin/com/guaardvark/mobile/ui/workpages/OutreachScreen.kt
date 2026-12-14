package com.guaardvark.mobile.ui.workpages

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.outlined.RadioButtonUnchecked
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import coil3.compose.AsyncImage
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.OutreachRowDto
import com.guaardvark.mobile.net.OutreachStatusDto
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import com.guaardvark.mobile.ui.jobs.localShortTime
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.time.Instant
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import javax.inject.Inject

/** The pre-flight panel's per-platform soft caps (platformLimits), 0 for none. */
private val PLATFORM_LIMITS = mapOf(
    "reddit" to (10000 to "outreach.limits.reddit"), "reddit_share" to (300 to "outreach.limits.redditShare"),
    "youtube" to (10000 to "outreach.limits.youtube"), "discord" to (2000 to "outreach.limits.discord"),
    "facebook" to (5000 to "outreach.limits.facebook"), "internal" to (0 to "outreach.limits.internal"),
)
private val PLATFORMS = listOf("reddit", "youtube", "discord", "facebook", "internal")
private val TONES = listOf("default", "engaging", "technical", "casual", "formal", "humorous")
private val HISTORY = listOf("posted", "aborted", "rejected", "unsupported")
private val URL_RE = Regex("https?://[^\\s)]+")

/** draftWords: a share reads as its title, then its body; any other draft as its text. */
fun outreachWords(row: OutreachRowDto): String {
    val raw = row.text ?: row.draftText ?: ""
    if (row.action?.lowercase() == "share" && raw.trimStart().startsWith("{")) {
        runCatching {
            val o = com.guaardvark.mobile.net.GxJson.parseToJsonElement(raw) as kotlinx.serialization.json.JsonObject
            val title = (o["title"] as? JsonPrimitive)?.content?.trim() ?: return@runCatching null
            val body = (o["body"] as? JsonPrimitive)?.content?.trim().orEmpty()
            listOf(title, body).filter { it.isNotEmpty() }.joinToString("\n\n")
        }.getOrNull()?.let { return it }
    }
    return raw
}

/** The draft being worked on, as the page's draft, action and pre-flight cards hold it. */
data class OutreachDraft(
    val row: OutreachRowDto,
    val text: String,
    val platform: String,
    val tone: String = "default",
)

data class PassWhen(val when_: String = "now", val atIso: String? = null)

data class OutreachUiState(
    val status: OutreachStatusDto? = null,
    val queue: List<OutreachRowDto> = emptyList(),
    val approved: List<OutreachRowDto> = emptyList(),
    val history: List<OutreachRowDto> = emptyList(),
    val historyFilter: String = "posted",
    val loading: Boolean = true,
    val busy: Boolean = false,
    val error: GxError? = null,
    val message: Msg? = null,
    val selected: OutreachDraft? = null,
    val passTopics: String = "",
    val passWhen: PassWhen = PassWhen(),
    val lastTaskId: Int? = null,
    val confirmEnable: Boolean = false,
    val confirmPosting: Boolean = false,
    val profile: com.guaardvark.mobile.net.OutreachProfileDto? = null,
    val profileForm: ProfileForm? = null,
    val newDraft: NewDraft? = null,
)

/** The New draft dialog. [seededId] is the row the LLM seed already wrote; Save updates it. */
data class NewDraft(
    val platform: String = "reddit", val action: String = "comment", val url: String = "", val threadId: String = "",
    val context: String = "", val body: String = "", val tone: String = "default", val grade: Double? = null,
    val seededId: Int? = null, val busy: Boolean = false, val scouting: Boolean = false, val errorKey: String? = null,
    val errorArgs: Map<String, Any?> = emptyMap(),
)

/** The profile dialog's form: keywords typed comma-separated, as profileToForm keeps them. */
data class ProfileForm(
    val name: String = "", val pitch: String = "", val siteUrl: String = "", val repoUrl: String = "", val handle: String = "",
    val videos: List<com.guaardvark.mobile.net.ProfileVideoDto> = emptyList(),
    val features: List<Triple<String, String, String>> = emptyList(),
    val busy: Boolean = false, val error: String? = null,
)

/**
 * OutreachPage: the status bar with the kill switch and the stop on all public posting (each
 * behind the page's confirmation), the passes, the queue, a draft's editing, redraft, pre-flight,
 * approve (blocked by the same pre-flight), save and reject, the approved drafts waiting for Post
 * now, and the history. Reads again every 15 s while shown, as the page does.
 */
@HiltViewModel
class OutreachViewModel @Inject constructor(store: MachineStore, connections: Connections) : MachineViewModel(store, connections) {
    private val _state = MutableStateFlow(OutreachUiState())
    val state: StateFlow<OutreachUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private var loadJob: Job? = null
    private var pollJob: Job? = null

    fun pull() = pulls.pull { refresh().join() }

    fun refresh(): Job {
        loadJob?.cancel()
        return viewModelScope.launch {
            val c = client() ?: run { _state.update { it.copy(loading = false) }; return@launch }
            // Each read on its own, as the page's fetchers are: one failing leaves the rest.
            try {
                val st = c.on(c.outreach, "/api/social-outreach/status") { status() }
                _state.update { it.copy(status = st, error = null) }
            } catch (e: GxError) {
                _state.update { it.copy(error = e as? GxError.Refused ?: it.error, message = if (e is GxError.Refused) it.message else Msg.of("outreach.errors.statusFetch", "error" to e.message, error = true)) }
            }
            try {
                val q = c.on(c.outreach, "/api/social-outreach/queue") { queue() }
                _state.update { s ->
                    // A selected draft that left the queue is let go, as fetchQueue does.
                    val sel = s.selected?.let { d -> q.firstOrNull { it.id == d.row.id }?.let { d.copy(row = it) } }
                    s.copy(queue = q, selected = sel)
                }
            } catch (e: GxError) {
                if (e !is GxError.Refused) _state.update { it.copy(message = Msg.of("outreach.errors.queueFetch", "error" to e.message, error = true)) }
            }
            // GxError only: a newer refresh cancels this one, and that is not a failed read.
            try {
                val l = c.on(c.outreach, "/api/social-outreach/approved") { approved() }
                _state.update { it.copy(approved = l) }
            } catch (e: GxError) {
                if (e !is GxError.Refused) _state.update { it.copy(message = Msg.of("outreach.errors.approvedFetch", "error" to e.message, error = true)) }
            }
            try {
                val l = c.on(c.outreach, "/api/social-outreach/audit") { audit(200) }
                _state.update { it.copy(history = l) }
            } catch (e: GxError) {
                if (e !is GxError.Refused) _state.update { it.copy(message = Msg.of("outreach.errors.historyFetch", "error" to e.message, error = true)) }
            }
            if (_state.value.profile == null) try {
                val r = c.on(c.outreach, "/api/social-outreach/profile") { profile() }
                _state.update { it.copy(profile = r.profile) }
            } catch (e: GxError) {
                if (e !is GxError.Refused) _state.update { it.copy(message = Msg.of("outreach.errors.profileFetch", "error" to e.message, error = true)) }
            }
            _state.update { it.copy(loading = false) }
        }.also { loadJob = it }
    }

    /** The page's 15 s tick, while the screen is shown. */
    fun startPolling() {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            refresh().join()
            while (isActive) {
                delay(15_000)
                refresh().join()
            }
        }
    }

    fun stopPolling() { pollJob?.cancel(); pollJob = null }

    fun dismiss() = _state.update { it.copy(message = null, error = null) }
    fun setHistoryFilter(f: String) = _state.update { it.copy(historyFilter = f) }
    fun setPassTopics(v: String) = _state.update { it.copy(passTopics = v) }
    fun setPassWhen(w: PassWhen) = _state.update { it.copy(passWhen = w) }

    fun select(row: OutreachRowDto?) = _state.update {
        it.copy(selected = row?.let { r -> OutreachDraft(r, r.draftText.orEmpty(), r.platform.ifEmpty { it.selected?.platform ?: "reddit" }) })
    }

    fun editDraft(change: (OutreachDraft) -> OutreachDraft) = _state.update { s -> s.copy(selected = s.selected?.let(change)) }

    fun openProfile(open: Boolean) = _state.update { s ->
        val p = s.profile
        s.copy(profileForm = if (!open) null else ProfileForm(
            p?.name.orEmpty(), p?.pitch.orEmpty(), p?.siteUrl.orEmpty(), p?.repoUrl.orEmpty(), p?.accountHandle.orEmpty(),
            p?.videos.orEmpty(), p?.features.orEmpty().map { Triple(it.key, it.blurb, it.keywords.joinToString(", ")) },
        ))
    }

    fun editProfile(change: (ProfileForm) -> ProfileForm) = _state.update { s -> s.copy(profileForm = s.profileForm?.let(change)) }

    /** handleSaveProfile: formToProfile, then the backend's answer on whether drafting can start. */
    fun saveProfile() = viewModelScope.launch {
        val f = _state.value.profileForm ?: return@launch
        val c = client() ?: return@launch
        editProfile { it.copy(busy = true, error = null) }
        val body = com.guaardvark.mobile.net.OutreachProfileDto(
            f.name, f.pitch, f.siteUrl, f.repoUrl, f.handle, f.videos,
            f.features.map { (k, b, kw) -> com.guaardvark.mobile.net.ProfileFeatureDto(k, b, kw.split(',').map { it.trim() }.filter { it.isNotEmpty() }) },
        )
        try {
            val r = c.on(c.outreach, "/api/social-outreach/profile") { saveProfile(com.guaardvark.mobile.net.ProfileSaveBody(body)) }
            _state.update { it.copy(profile = r.profile, profileForm = null,
                message = Msg.of(if (r.configured) "outreach.info.profileSaved" else "outreach.info.profileSavedIncomplete")) }
        } catch (e: GxError) {
            editProfile { it.copy(busy = false, error = e.message) }
        }
    }

    fun openNewDraft() = _state.update { it.copy(newDraft = NewDraft(platform = it.selected?.platform ?: "reddit"), message = null) }
    fun editNewDraft(change: (NewDraft) -> NewDraft) = _state.update { s -> s.copy(newDraft = s.newDraft?.let(change)) }

    /** closeNewDraftModal: a row the LLM seed wrote and was not saved is rejected again. */
    fun closeNewDraft() = viewModelScope.launch {
        val nd = _state.value.newDraft ?: return@launch
        if (nd.busy) return@launch
        _state.update { it.copy(newDraft = null) }
        nd.seededId?.let { id ->
            val c = client() ?: return@launch
            runCatching { c.on(c.outreach, "/api/social-outreach/reject/$id") { reject(id) } }
            refresh()
        }
    }

    /** handleScoutUrl: fills the topic (when empty), the thread id and the platform. */
    fun scout() = viewModelScope.launch {
        val nd = _state.value.newDraft ?: return@launch
        val url = nd.url.trim()
        if (!Regex("^https?://", RegexOption.IGNORE_CASE).containsMatchIn(url)) { editNewDraft { it.copy(errorKey = "outreach.errors.needUrl") }; return@launch }
        val c = client() ?: return@launch
        editNewDraft { it.copy(scouting = true, errorKey = null) }
        try {
            val out = c.on(c.outreach, "/api/social-outreach/scout-url") { scoutUrl(buildJsonObject { put("url", url) }) }
            editNewDraft {
                it.copy(scouting = false, context = it.context.ifBlank { out.threadContext.orEmpty() },
                    threadId = it.threadId.ifBlank { out.targetThreadId.orEmpty() }, platform = out.suggestedPlatform ?: it.platform)
            }
            _state.update { it.copy(message = Msg(key = AppStoppedMsg.SCOUTED, args = mapOf("host" to out.hostname, "source" to out.source))) }
        } catch (e: GxError) {
            editNewDraft { it.copy(scouting = false, errorKey = "outreach.errors.scout", errorArgs = mapOf("error" to e.message)) }
        }
    }

    /** handleSeedNewDraftLLM */
    fun seed() = viewModelScope.launch {
        val nd = _state.value.newDraft ?: return@launch
        if (nd.context.isBlank()) { editNewDraft { it.copy(errorKey = "outreach.errors.needContext") }; return@launch }
        val c = client() ?: return@launch
        editNewDraft { it.copy(busy = true, errorKey = null) }
        try {
            val out = c.on(c.outreach, "/api/social-outreach/draft-comment") {
                draftComment(buildJsonObject {
                    put("platform", nd.platform)
                    put("mode", if (nd.action == "share") "share" else "comment")
                    put("thread_context", nd.context)
                    put("target_url", nd.url.ifEmpty { null }?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
                    put("target_thread_id", nd.threadId.ifEmpty { null }?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
                    put("tone", nd.tone)
                    put("share_target", nd.threadId.ifEmpty { nd.url }.ifEmpty { "(unspecified)" })
                    if (nd.url.isNotEmpty()) put("share_link", nd.url)
                })
            }
            editNewDraft { it.copy(busy = false, body = out.draft.orEmpty(), grade = out.grade, seededId = out.auditId ?: it.seededId) }
            refresh()
        } catch (e: GxError) {
            editNewDraft { it.copy(busy = false, errorKey = "outreach.errors.seed", errorArgs = mapOf("error" to e.message)) }
        }
    }

    /** handleSaveNewDraft: update the seeded row, or create one; then select it. */
    fun saveNewDraft() = viewModelScope.launch {
        val nd = _state.value.newDraft ?: return@launch
        if (nd.body.isBlank()) { editNewDraft { it.copy(errorKey = "outreach.errors.emptyBody") }; return@launch }
        val c = client() ?: return@launch
        editNewDraft { it.copy(busy = true, errorKey = null) }
        val payload = buildJsonObject {
            put("platform", nd.platform)
            put("action", nd.action)
            put("target_url", nd.url.ifEmpty { null }?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
            put("target_thread_id", nd.threadId.ifEmpty { null }?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
            put("draft_text", nd.body)
            if (nd.seededId == null) put("grade_score", nd.grade?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        }
        try {
            val row = nd.seededId?.let { id -> c.on(c.outreach, "/api/social-outreach/drafts/$id") { patchDraft(id, payload) } }
                ?: c.on(c.outreach, "/api/social-outreach/drafts") { createDraft(payload) }
            _state.update {
                it.copy(newDraft = null, message = Msg.of(if (nd.seededId != null) "outreach.info.updatedDraft" else "outreach.info.createdDraft", "id" to row.id),
                    selected = OutreachDraft(row, row.draftText.orEmpty(), row.platform.ifEmpty { nd.platform }, nd.tone))
            }
            refresh()
        } catch (e: GxError) {
            editNewDraft { it.copy(busy = false, errorKey = "outreach.errors.save", errorArgs = mapOf("error" to e.message)) }
        }
    }

    fun askEnable(open: Boolean) = _state.update { it.copy(confirmEnable = open) }
    fun askPosting(open: Boolean) = _state.update { it.copy(confirmPosting = open) }

    /** confirmEnableToggle: kill when on, enable when off. */
    fun toggleEnabled() = viewModelScope.launch {
        val st = _state.value.status ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(confirmEnable = false, busy = true) }
        try {
            if (st.enabled) c.on(c.outreach, "/api/social-outreach/kill") { kill() } else c.on(c.outreach, "/api/social-outreach/enable") { enable() }
            refresh()
        } catch (e: GxError) {
            fail(e, "outreach.errors.toggle")
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }

    /** confirmPostingStopToggle */
    fun togglePosting() = viewModelScope.launch {
        val st = _state.value.status ?: return@launch
        val c = client() ?: return@launch
        val stopping = !st.postingStopped
        _state.update { it.copy(confirmPosting = false, busy = true) }
        try {
            if (stopping) {
                val r = c.on(c.outreach, "/api/social-outreach/stop-posting") { stopPosting() }
                _state.update { it.copy(message = Msg(key = AppStoppedMsg.KEY, args = mapOf("held" to r.heldPublishes, "inFlight" to r.inFlightPublishes))) }
            } else {
                c.on(c.outreach, "/api/social-outreach/resume-posting") { resumePosting() }
                _state.update { it.copy(message = Msg.of("outreach.info.postingResumed")) }
            }
            refresh()
        } catch (e: GxError) {
            fail(e, if (stopping) "outreach.errors.stop" else "outreach.errors.resume")
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }

    private fun fail(e: GxError, key: String) = _state.update {
        if (e is GxError.Refused) it.copy(error = e) else it.copy(message = Msg.of(key, "error" to e.message, error = true))
    }

    /** handleRunPass: YouTube chains the drafting; topics go to the Reddit and YouTube passes; a later time schedules it. */
    fun runPass(platform: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        val s = _state.value
        _state.update { it.copy(busy = true, message = null) }
        val topics = s.passTopics.split(Regex("[,;\n]+")).map { it.trim() }.filter { it.isNotEmpty() }
        val body = buildJsonObject {
            put("platform", platform)
            if (platform == "youtube") put("chain_draft", true)
            if (topics.isNotEmpty() && (platform == "youtube" || platform == "reddit")) put("topics", JsonArray(topics.map { JsonPrimitive(it) }))
            if (s.passWhen.when_ != "now") {
                put("when", s.passWhen.when_)
                s.passWhen.atIso?.takeIf { s.passWhen.when_ == "at" }?.let { put("at", it) }
            }
        }
        try {
            val out = c.on(c.outreach, "/api/social-outreach/run-pass") { runPass(body) }
            if (s.passWhen.when_ != "now") {
                _state.update {
                    it.copy(message = if (s.passWhen.when_ == "at") Msg(key = AppStoppedMsg.ADDED_AT, args = mapOf("at" to s.passWhen.atIso)) else Msg.of("jobs.nightShift.added"))
                }
                return@launch
            }
            val taskId = (out["task_id"] as? JsonPrimitive)?.content?.toIntOrNull()
            _state.update {
                it.copy(lastTaskId = taskId ?: it.lastTaskId,
                    message = out.messageText()?.let { m -> Msg.raw(m) } ?: Msg.of("outreach.info.passQueued", "platform" to platform, "id" to taskId))
            }
            refresh()
            // A pass takes seconds to minutes on the worker; read again shortly so its drafts show.
            launch { delay(8000); refresh() }
        } catch (e: GxError) {
            fail(e, "outreach.errors.runPass")
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }

    fun approve() = viewModelScope.launch {
        val d = _state.value.selected ?: return@launch
        if (preflight(d).blocksApprove) return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(busy = true, message = null) }
        try {
            val row = c.on(c.outreach, "/api/social-outreach/approve/${d.row.id}") { approve(d.row.id, buildJsonObject { put("draft_text", d.text) }) }
            _state.update { it.copy(selected = null, message = Msg(key = AppStoppedMsg.APPROVED, args = mapOf("id" to d.row.id, "next" to row.next))) }
            refresh()
        } catch (e: GxError) {
            fail(e, "outreach.errors.approve")
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }

    fun reject() = viewModelScope.launch {
        val d = _state.value.selected ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(busy = true, message = null) }
        try {
            c.on(c.outreach, "/api/social-outreach/reject/${d.row.id}") { reject(d.row.id) }
            _state.update { it.copy(selected = null, message = Msg.of("outreach.info.rejected", "id" to d.row.id)) }
            refresh()
        } catch (e: GxError) {
            fail(e, "outreach.errors.reject")
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }

    fun saveEdit() = viewModelScope.launch {
        val d = _state.value.selected ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(busy = true, message = null) }
        try {
            val updated = c.on(c.outreach, "/api/social-outreach/drafts/${d.row.id}") {
                patchDraft(d.row.id, buildJsonObject { put("draft_text", d.text); put("platform", d.platform) })
            }
            _state.update { it.copy(selected = d.copy(row = updated), message = Msg.of("outreach.info.saved", "id" to d.row.id)) }
            refresh()
        } catch (e: GxError) {
            fail(e, "outreach.errors.save")
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }

    /** handleRedraft: a new draft at another angle replaces this one, which is rejected. */
    fun redraft() = viewModelScope.launch {
        val d = _state.value.selected ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(busy = true, message = null) }
        try {
            val out = c.on(c.outreach, "/api/social-outreach/draft-comment") {
                draftComment(buildJsonObject {
                    put("platform", d.platform)
                    put("thread_context", d.row.draftText?.takeIf { it.isNotEmpty() }?.let { "(prior draft was: \"$it\") — redraft with a different angle." } ?: "")
                    d.row.targetUrl?.let { put("target_url", it) }
                    d.row.targetThreadId?.let { put("target_thread_id", it) }
                    put("tone", d.tone)
                    put("mode", "comment")
                })
            }
            _state.update {
                it.copy(selected = d.copy(text = out.draft.orEmpty()),
                    message = Msg.of("outreach.info.redrafted", "grade" to String.format(java.util.Locale.ROOT, "%.2f", out.grade ?: 0.0), "reason" to out.reason.orEmpty()))
            }
            runCatching { c.on(c.outreach, "/api/social-outreach/reject/${d.row.id}") { reject(d.row.id) } }
            refresh().join()
            out.auditId?.let { id -> _state.value.queue.firstOrNull { it.id == id }?.let { row -> _state.update { s -> s.copy(selected = OutreachDraft(row, row.draftText.orEmpty(), row.platform, d.tone)) } } }
        } catch (e: GxError) {
            fail(e, "outreach.errors.redraft")
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }
}

/** Messages the page builds from several keys, joined when shown. */
object AppStoppedMsg {
    const val KEY = "app.outreach.postingStopped"
    const val APPROVED = "app.outreach.approved"
    const val ADDED_AT = "app.outreach.addedAt"
    const val SCOUTED = "app.outreach.scouted"
}

data class Preflight(val present: Boolean, val lengthOk: Boolean?, val linksOk: Boolean?, val gradeOk: Boolean?, val chars: Int, val max: Int, val limitKey: String?, val urls: List<String>) {
    /** preflightBlocksApprove */
    val blocksApprove: Boolean get() = lengthOk == false || gradeOk == false || !present
}

fun preflight(d: OutreachDraft): Preflight {
    val (max, key) = PLATFORM_LIMITS[d.platform] ?: (0 to null)
    val urls = URL_RE.findAll(d.text).map { it.value }.toList()
    return Preflight(
        present = d.text.isNotBlank(),
        lengthOk = if (max == 0) null else d.text.isNotEmpty() && d.text.length <= max,
        linksOk = if (urls.isEmpty()) null else urls.all { Regex("^https?://\\S+$").matches(it) },
        gradeOk = d.row.gradeScore?.let { it >= 0.7 },
        chars = d.text.length, max = max, limitKey = key, urls = urls,
    )
}

@Composable
private fun messageText(m: Msg): String = when (m.key) {
    AppStoppedMsg.KEY -> {
        val held = m.args["held"] as? Int ?: 0
        val inFlight = m.args["inFlight"] as? Int ?: 0
        tr("outreach.info.postingStopped", "count" to held) + if (inFlight > 0) " " + tr("outreach.info.inFlight", "count" to inFlight) else ""
    }
    AppStoppedMsg.APPROVED -> (tr("outreach.info.approved", "id" to m.args["id"]) + " " + (m.args["next"] as? String).orEmpty()).trim()
    AppStoppedMsg.SCOUTED -> tr("outreach.info.scouted", "host" to ((m.args["host"] as? String) ?: tr("outreach.info.scoutedUrl")), "source" to m.args["source"])
    AppStoppedMsg.ADDED_AT -> tr("jobs.nightShift.addedAt", "time" to ((m.args["at"] as? String)?.let(::localShortTime) ?: ""))
    else -> com.guaardvark.mobile.ui.library.msgText(m)
}

@Composable
private fun lastPostAgo(seconds: Long): String {
    val minutes = seconds / 60
    if (minutes < 60) return tr("outreach.header.lastPost", "count" to minutes.toInt(), "minutes" to minutes.toInt())
    val hours = minutes / 60
    if (hours < 24) return tr("outreach.header.lastPostHours", "count" to hours.toInt())
    return tr("outreach.header.lastPostDays", "count" to (hours / 24).toInt())
}

/** OutreachPage on a phone: the status bar, then the passes, the queue, the approved drafts and the history, one column. */
@Composable
fun OutreachScreen(onAddKey: (String) -> Unit, onOpenApprovals: () -> Unit, onOpenJobs: () -> Unit, onOpenWeb: (String) -> Unit, vm: OutreachViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val machine by vm.machine.collectAsStateWithLifecycle()
    val uri = LocalUriHandler.current
    LifecycleResumeEffect(Unit) {
        vm.startPolling()
        onPauseOrDispose { vm.stopPolling() }
    }
    val media = rememberMachineMedia(machine?.id, vm.clientFor(machine))
    androidx.compose.runtime.CompositionLocalProvider(LocalMachineMedia provides media) {
    Column(Modifier.fillMaxSize().testTag("outreach")) {
        if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        RefreshBox(refreshing, { vm.pull() }, Modifier.weight(1f)) {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(10.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                item { StatusCard(state, vm, onOpenJobs) }
                state.error?.let { e -> item { PageFeedback(null, e, vm::dismiss, { machine?.id?.let(onAddKey) }) } }
                state.message?.let { m ->
                    item {
                        Card(Modifier.fillMaxWidth()) {
                            Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                                Text(messageText(m), Modifier.weight(1f).padding(vertical = 8.dp), color = if (m.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                                TextButton(onClick = vm::dismiss) { Text(tr("common.dismiss")) }
                            }
                        }
                    }
                }
                item { ProfileCard(state.profile, vm) }
                item { PassCard(state, vm) }
                item {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(tr("outreach.queue.title", "count" to state.queue.size), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                        TextButton(onClick = vm::openNewDraft, modifier = Modifier.testTag("newOutreachDraft")) { Text(tr("outreach.queue.new")) }
                        IconButton(onClick = { vm.pull() }) { Icon(Icons.Default.Refresh, tr("outreach.header.refresh")) }
                    }
                }
                when {
                    state.loading && state.queue.isEmpty() -> item { LoadingRow() }
                    state.queue.isEmpty() -> item { EmptyCard(tr("outreach.queue.empty")) }
                    else -> items(state.queue, key = { "q-${it.id}" }) { row ->
                        Card(Modifier.fillMaxWidth().clickable { vm.select(row) }.testTag("draft-${row.id}")) {
                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.Center) {
                                    Pill(row.platform)
                                    row.gradeScore?.let { g -> Pill(tr("outreach.queue.grade", "grade" to String.format(java.util.Locale.ROOT, "%.2f", g)), if (g >= 0.7) "ok" else "warn") }
                                    if (row.imageUrl != null) Pill(tr("outreach.draftImage.chip"))
                                    Text("#${row.id}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                Text(outreachWords(row).ifBlank { tr("outreach.queue.emptyDraft") }, style = MaterialTheme.typography.bodyMedium, maxLines = 4, overflow = TextOverflow.Ellipsis)
                                row.targetUrl?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                            }
                        }
                    }
                }
                if (state.approved.isNotEmpty()) {
                    item {
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(tr("outreach.queue.approvedWaiting", "count" to state.approved.size), style = MaterialTheme.typography.titleSmall)
                            Text(stripTags(tr("outreach.queue.approvedNote")), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            TextButton(onClick = onOpenApprovals) { Text(tr("navigation.items.approvals")) }
                        }
                    }
                    items(state.approved, key = { "a-${it.id}" }) { row ->
                        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                            Pill(row.platform)
                            Text(outreachWords(row), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        HorizontalDivider()
                        Text(tr("outreach.history.title"), style = MaterialTheme.typography.titleMedium)
                        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            (HISTORY + "all").forEach { f -> FilterChip(state.historyFilter == f, { vm.setHistoryFilter(f) }, label = { Text(tr("outreach.statuses.$f")) }) }
                        }
                    }
                }
                val filtered = if (state.historyFilter == "all") state.history.filter { it.status in HISTORY } else state.history.filter { it.status == state.historyFilter }
                if (filtered.isEmpty()) item { EmptyCard(tr("outreach.history.empty")) }
                items(filtered, key = { "h-${it.id}" }) { row ->
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.Center) {
                                Pill(row.platform)
                                Pill(tr("outreach.statuses.${row.status}").takeIf { !it.startsWith("outreach.") } ?: row.status,
                                    when (row.status) { "posted" -> "ok"; "aborted" -> "error"; "unsupported" -> "warn"; else -> "neutral" })
                                row.createdAt?.let { Text(localShortTime(it), style = MaterialTheme.typography.labelSmall) }
                                Text("#${row.id}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            if (row.targetUrl != null) Text(row.targetUrl!!, Modifier.clickable { runCatching { uri.openUri(row.targetUrl!!) } },
                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            else Text(tr("outreach.history.noTarget"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text((row.postedText ?: row.draftText ?: "").trim(), style = MaterialTheme.typography.bodySmall, maxLines = 4, overflow = TextOverflow.Ellipsis)
                            row.abortReason?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                        }
                    }
                }
                item {
                    // The profile, the source and snippets, the citation helper, typing rhythm,
                    // infographics and New draft are still the web UI's.
                    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(listOf(tr("outreach.snippets.title"), tr("outreach.citation.title"), tr("outreach.typing.title"),
                                tr("outreach.infographics.title"), tr("outreach.newDraft.title")).joinToString(" · "), style = MaterialTheme.typography.bodySmall)
                            OutlinedButton(onClick = { onOpenWeb("/outreach") }) { Text(androidx.compose.ui.res.stringResource(com.guaardvark.mobile.R.string.open_in_web_ui)) }
                        }
                    }
                }
            }
        }
    }
    state.selected?.let { DraftSheet(it, state, vm) }
    state.profileForm?.let { ProfileSheet(it, vm) }
    state.newDraft?.let { NewDraftSheet(it, vm) }
    if (state.confirmEnable) state.status?.let { st ->
        ConfirmDialog(
            title = if (st.enabled) tr("outreach.enableDialog.disableTitle") else tr("outreach.enableDialog.enableTitle"),
            text = if (st.enabled) tr("outreach.enableDialog.disableBody") else tr("outreach.enableDialog.enableBody"),
            confirmLabel = if (st.enabled) tr("outreach.enableDialog.disable") else tr("outreach.enableDialog.enable"),
            destructive = st.enabled, onConfirm = { vm.toggleEnabled() }, onDismiss = { vm.askEnable(false) },
            dismissLabel = tr("outreach.enableDialog.cancel"),
        )
    }
    if (state.confirmPosting) state.status?.let { st ->
        ConfirmDialog(
            title = if (st.postingStopped) tr("outreach.postingDialog.resumeTitle") else tr("outreach.postingDialog.stopTitle"),
            text = if (st.postingStopped) tr("outreach.postingDialog.resumeBody") else tr("outreach.postingDialog.stopBody"),
            confirmLabel = if (st.postingStopped) tr("outreach.postingDialog.resume") else tr("outreach.postingDialog.stop"),
            destructive = !st.postingStopped, onConfirm = { vm.togglePosting() }, onDismiss = { vm.askPosting(false) },
            dismissLabel = tr("outreach.postingDialog.cancel"),
        )
    }
    }
}

@Composable
private fun StatusCard(state: OutreachUiState, vm: OutreachViewModel, onOpenJobs: () -> Unit) {
    val st = state.status
    Card(Modifier.fillMaxWidth().testTag("outreachStatus")) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(tr("outreach.header.title"), style = MaterialTheme.typography.titleLarge)
            if (st == null) { CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp); return@Column }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                // The kill switch: a tap asks first, as the page's chip does.
                FilterChip(st.enabled, { vm.askEnable(true) }, enabled = !state.busy, modifier = Modifier.testTag("outreachEnabled"),
                    label = { Text(if (st.enabled) tr("outreach.header.enabled") else tr("outreach.header.disabled")) })
                Pill(tr("outreach.header.approvalChip"), "warn")
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                st.cadence.forEach { (p, c) ->
                    if (c.redis == "unavailable") Pill(tr("outreach.header.redisOffline", "platform" to p), "warn")
                    else Pill(tr("outreach.header.cadence", "platform" to p, "posts" to c.postsIn24h, "cap" to c.dailyCap) +
                        (c.lastPostSecondsAgo?.let { " · " + lastPostAgo(it) } ?: ""))
                }
            }
            OutlinedButton(
                onClick = { vm.askPosting(true) }, enabled = !state.busy, modifier = Modifier.testTag("stopPosting"),
                colors = ButtonDefaults.outlinedButtonColors(contentColor = if (st.postingStopped) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error),
            ) { Text(if (st.postingStopped) tr("outreach.header.resumePosting") else tr("outreach.header.stopPosting")) }
            if (st.postingStopped) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                    Text(tr("outreach.header.postingStoppedAlert"), Modifier.padding(10.dp), color = MaterialTheme.colorScheme.onErrorContainer, style = MaterialTheme.typography.bodySmall)
                }
            }
            state.lastTaskId?.let { id -> TextButton(onClick = onOpenJobs) { Text(stripTags(tr("outreach.header.lastPass", "id" to id))) } }
            Text(tr("outreach.header.howItWorks"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun PassCard(state: OutreachUiState, vm: OutreachViewModel) {
    val context = LocalContext.current
    val st = state.status
    val canRun = !state.busy && st?.enabled == true && !st.postingStopped
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                state.passTopics, vm::setPassTopics, Modifier.fillMaxWidth(), label = { Text(tr("outreach.queue.passTopics")) },
                placeholder = { Text(tr("outreach.queue.passTopicsPlaceholder")) }, supportingText = { Text(tr("outreach.queue.passTopicsHelp")) },
            )
            Text(tr("jobs.nightShift.whenLabel"), style = MaterialTheme.typography.labelMedium)
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                FilterChip(state.passWhen.when_ == "now", { vm.setPassWhen(PassWhen()) }, label = { Text(tr("jobs.nightShift.whenNow")) })
                FilterChip(state.passWhen.when_ == "night_shift", { vm.setPassWhen(PassWhen("night_shift")) }, label = { Text(tr("jobs.nightShift.when.night")) })
                FilterChip(state.passWhen.when_ == "at", {
                    // AtTimeDialog: a date, then a time, sent as ISO.
                    val now = ZonedDateTime.now()
                    DatePickerDialog(context, { _, y, m, d ->
                        TimePickerDialog(context, { _, h, min ->
                            val at = ZonedDateTime.of(y, m + 1, d, h, min, 0, 0, ZoneId.systemDefault())
                            vm.setPassWhen(PassWhen("at", at.toInstant().toString()))
                        }, now.hour, now.minute, android.text.format.DateFormat.is24HourFormat(context)).show()
                    }, now.year, now.monthValue - 1, now.dayOfMonth).show()
                }, label = {
                    Text(state.passWhen.atIso?.takeIf { state.passWhen.when_ == "at" }?.let {
                        DateTimeFormatter.ofLocalizedDateTime(FormatStyle.SHORT).format(Instant.parse(it).atZone(ZoneId.systemDefault()))
                    } ?: tr("jobs.nightShift.atMenu"))
                })
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { vm.runPass("reddit") }, enabled = canRun) { Text(tr("outreach.queue.redditPass")) }
                Button(onClick = { vm.runPass("youtube") }, enabled = canRun) { Text(tr("outreach.queue.youtubePass")) }
                OutlinedButton(onClick = { vm.runPass("self_share") }, enabled = canRun) { Text(tr("outreach.queue.selfShare")) }
            }
            Text(tr("outreach.queue.youtubePassNote"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun Gate(label: String, passed: Boolean?, detail: String? = null) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        when (passed) {
            null -> Icon(Icons.Outlined.RadioButtonUnchecked, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.outline)
            true -> Icon(Icons.Outlined.CheckCircle, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.primary)
            false -> Icon(Icons.Outlined.ErrorOutline, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.tertiary)
        }
        Text(label + (detail?.let { " $it" } ?: ""), style = MaterialTheme.typography.bodySmall)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DraftSheet(d: OutreachDraft, state: OutreachUiState, vm: OutreachViewModel) {
    val uri = LocalUriHandler.current
    val pf = preflight(d)
    val busy = state.busy
    ModalBottomSheet(onDismissRequest = { if (!busy) vm.select(null) }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).imePadding().navigationBarsPadding().padding(horizontal = 18.dp).padding(bottom = 16.dp).testTag("draftSheet"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(tr("outreach.selected.title"), style = MaterialTheme.typography.titleLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("#${d.row.id}", style = MaterialTheme.typography.labelMedium)
                Pill(tr("outreach.statuses.${d.row.status}").takeIf { !it.startsWith("outreach.") } ?: d.row.status)
                d.row.taskId?.let { Text(tr("outreach.selected.taskId", "id" to it), style = MaterialTheme.typography.labelSmall) }
            }
            // The page's Source card.
            d.row.targetUrl?.let { url -> Text(url, Modifier.clickable { runCatching { uri.openUri(url) } }, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary) }
            d.row.createdAt?.let { Text(tr("outreach.source.drafted", "date" to localShortTime(it)), style = MaterialTheme.typography.labelSmall) }
            d.row.targetThreadId?.let { Text(tr("outreach.source.threadId", "id" to it), style = MaterialTheme.typography.labelSmall) }
            d.row.imageUrl?.let { img ->
                val media = LocalMachineMedia.current
                media.loader?.let { loader ->
                    AsyncImage(model = media.model(img), contentDescription = d.row.imageAlt, imageLoader = loader, modifier = Modifier.fillMaxWidth().heightIn(max = 240.dp))
                }
            }
            HorizontalDivider()
            val platformNames = PLATFORMS.associateWith { tr("outreach.platforms.$it") }
            val toneNames = TONES.associateWith { tr("outreach.tones.$it") }
            SelectField(tr("outreach.drafting.platform"), PLATFORMS, d.platform, { platformNames[it] ?: it }, { p -> p?.let { v -> vm.editDraft { it.copy(platform = v) } } }, enabled = !busy)
            SelectField(tr("outreach.drafting.tone"), TONES, d.tone, { toneNames[it] ?: it }, { t -> t?.let { v -> vm.editDraft { it.copy(tone = v) } } }, enabled = !busy)
            OutlinedButton(onClick = { vm.redraft() }, enabled = !busy) { Text(tr("outreach.drafting.redraft")) }
            Text(tr("outreach.drafting.redraftTooltip"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            OutlinedTextField(
                d.text, { v -> vm.editDraft { it.copy(text = v) } }, Modifier.fillMaxWidth().testTag("draftText"),
                placeholder = { Text(tr("outreach.drafting.placeholder")) }, minLines = 6, enabled = !busy,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(tr("outreach.drafting.words", "count" to d.text.trim().split(Regex("\\s+")).count { it.isNotEmpty() }), style = MaterialTheme.typography.labelSmall)
                Text(tr("outreach.drafting.chars", "count" to d.text.length), style = MaterialTheme.typography.labelSmall)
                Text(tr("outreach.drafting.linkCount", "count" to pf.urls.size), style = MaterialTheme.typography.labelSmall)
            }
            HorizontalDivider()
            Text(tr("outreach.preflight.title"), style = MaterialTheme.typography.titleSmall)
            Gate(tr("outreach.preflight.draftPresent"), pf.present)
            Gate(tr("outreach.preflight.lengthOk"), pf.lengthOk,
                if (pf.max > 0) tr("outreach.preflight.lengthDetail", "count" to pf.chars, "max" to pf.max, "label" to (pf.limitKey?.let { tr(it) } ?: d.platform)) else tr("outreach.preflight.noCap"))
            Gate(tr("outreach.preflight.linksOk"), pf.linksOk, if (pf.urls.isEmpty()) tr("outreach.preflight.none") else null)
            Gate(tr("outreach.preflight.gradeOk"), pf.gradeOk, d.row.gradeScore?.let { String.format(java.util.Locale.ROOT, "(%.2f)", it) })
            HorizontalDivider()
            Text(tr("outreach.action.title"), style = MaterialTheme.typography.titleSmall)
            Button(onClick = { vm.approve() }, enabled = !busy && !pf.blocksApprove, modifier = Modifier.fillMaxWidth().testTag("approveDraft")) { Text(tr("outreach.action.approve")) }
            if (pf.blocksApprove) Text(tr("outreach.action.fixWarnings"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { vm.saveEdit() }, enabled = !busy && d.row.status == "drafted" && pf.present) { Text(tr("outreach.action.saveEdits")) }
                OutlinedButton(onClick = { vm.reject() }, enabled = !busy, colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error)) { Text(tr("outreach.action.reject")) }
            }
            Text(tr("outreach.action.note"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun ProfileCard(p: com.guaardvark.mobile.net.OutreachProfileDto?, vm: OutreachViewModel) {
    val configured = p != null && p.name.isNotBlank() && p.pitch.isNotBlank()
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("outreach.profile.title"), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                TextButton(onClick = { vm.openProfile(true) }) { Text(if (configured) tr("outreach.profile.edit") else tr("outreach.profile.setUp")) }
            }
            if (p == null || !configured) { Text(tr("outreach.profile.empty"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant); return@Column }
            Text(p.name, style = MaterialTheme.typography.bodyLarge)
            Text(p.pitch, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 4, overflow = TextOverflow.Ellipsis)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                if (p.siteUrl.isNotBlank()) Pill(tr("outreach.profile.site"), "ok")
                if (p.repoUrl.isNotBlank()) Pill(tr("outreach.profile.repo"), "ok")
                if (p.accountHandle.isNotBlank()) Pill("@${p.accountHandle}")
                Pill(tr("outreach.profile.videoCount", "count" to p.videos.size))
                Pill(tr("outreach.profile.featureCount", "count" to p.features.size))
            }
            if (p.siteUrl.isBlank()) Text(tr("outreach.profile.noSiteUrl"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ProfileSheet(f: ProfileForm, vm: OutreachViewModel) {
    val on = !f.busy
    ModalBottomSheet(onDismissRequest = { if (on) vm.openProfile(false) }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).imePadding().navigationBarsPadding().padding(horizontal = 18.dp).padding(bottom = 16.dp).testTag("profileSheet"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(tr("outreach.profileDialog.title"), style = MaterialTheme.typography.titleLarge)
            Text(tr("outreach.profileDialog.subtitle"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            f.error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            OutlinedTextField(f.name, { v -> vm.editProfile { it.copy(name = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.profileDialog.name")) },
                placeholder = { Text(tr("outreach.profileDialog.namePlaceholder")) }, singleLine = true, enabled = on)
            OutlinedTextField(f.handle, { v -> vm.editProfile { it.copy(handle = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.profileDialog.handle")) },
                placeholder = { Text(tr("outreach.profileDialog.handlePlaceholder")) }, singleLine = true, enabled = on)
            OutlinedTextField(f.pitch, { v -> vm.editProfile { it.copy(pitch = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.profileDialog.pitch")) },
                placeholder = { Text(tr("outreach.profileDialog.pitchPlaceholder")) }, minLines = 2, enabled = on)
            OutlinedTextField(f.siteUrl, { v -> vm.editProfile { it.copy(siteUrl = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.profileDialog.siteUrl")) },
                supportingText = { Text(tr("outreach.profileDialog.siteUrlHelp")) }, singleLine = true, enabled = on)
            OutlinedTextField(f.repoUrl, { v -> vm.editProfile { it.copy(repoUrl = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.profileDialog.repoUrl")) },
                supportingText = { Text(tr("outreach.profileDialog.repoUrlHelp")) }, singleLine = true, enabled = on)
            HorizontalDivider()
            Text(tr("outreach.profileDialog.videos"), style = MaterialTheme.typography.titleSmall)
            if (f.videos.isEmpty()) Text(tr("outreach.profileDialog.videosEmpty"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            f.videos.forEachIndexed { i, vid ->
                OutlinedTextField(vid.label, { v -> vm.editProfile { it.copy(videos = it.videos.mapIndexed { j, x -> if (j == i) x.copy(label = v) else x }) } }, Modifier.fillMaxWidth(),
                    label = { Text(tr("outreach.profileDialog.label")) }, singleLine = true, enabled = on)
                OutlinedTextField(vid.url, { v -> vm.editProfile { it.copy(videos = it.videos.mapIndexed { j, x -> if (j == i) x.copy(url = v) else x }) } }, Modifier.fillMaxWidth(),
                    label = { Text(tr("outreach.profileDialog.url")) }, singleLine = true, enabled = on)
                TextButton(onClick = { vm.editProfile { it.copy(videos = it.videos.filterIndexed { j, _ -> j != i }) } }, enabled = on) { Text(tr("outreach.profileDialog.remove"), color = MaterialTheme.colorScheme.error) }
            }
            OutlinedButton(onClick = { vm.editProfile { it.copy(videos = it.videos + com.guaardvark.mobile.net.ProfileVideoDto()) } }, enabled = on) { Text(tr("outreach.profileDialog.addVideo")) }
            HorizontalDivider()
            Text(tr("outreach.profileDialog.features"), style = MaterialTheme.typography.titleSmall)
            Text(tr("outreach.profileDialog.featuresNote"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            f.features.forEachIndexed { i, (key, blurb, kw) ->
                fun set(t: Triple<String, String, String>) = vm.editProfile { it.copy(features = it.features.mapIndexed { j, x -> if (j == i) t else x }) }
                OutlinedTextField(key, { set(Triple(it, blurb, kw)) }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.profileDialog.key")) }, singleLine = true, enabled = on)
                OutlinedTextField(blurb, { set(Triple(key, it, kw)) }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.profileDialog.blurb")) }, enabled = on)
                OutlinedTextField(kw, { set(Triple(key, blurb, it)) }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.profileDialog.keywords")) },
                    placeholder = { Text(tr("outreach.profileDialog.keywordsPlaceholder")) }, enabled = on)
                TextButton(onClick = { vm.editProfile { it.copy(features = it.features.filterIndexed { j, _ -> j != i }) } }, enabled = on) { Text(tr("outreach.profileDialog.remove"), color = MaterialTheme.colorScheme.error) }
            }
            OutlinedButton(onClick = { vm.editProfile { it.copy(features = it.features + Triple("", "", "")) } }, enabled = on) { Text(tr("outreach.profileDialog.addFeature")) }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                TextButton(onClick = { vm.openProfile(false) }, enabled = on) { Text(tr("outreach.profileDialog.cancel")) }
                Button(onClick = { vm.saveProfile() }, enabled = on) { Text(tr("outreach.profileDialog.save")) }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun NewDraftSheet(nd: NewDraft, vm: OutreachViewModel) {
    val on = !nd.busy && !nd.scouting
    val platformNames = PLATFORMS.associateWith { tr("outreach.platforms.$it") + if (it == "internal") " " + tr("outreach.newDraft.notPosted") else "" }
    val toneNames = TONES.associateWith { tr("outreach.tones.$it") }
    val actions = mapOf("comment" to tr("outreach.newDraft.actionComment"), "share" to tr("outreach.newDraft.actionShare"))
    ModalBottomSheet(onDismissRequest = { vm.closeNewDraft() }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).imePadding().navigationBarsPadding().padding(horizontal = 18.dp).padding(bottom = 16.dp).testTag("newDraftSheet"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(tr("outreach.newDraft.title"), style = MaterialTheme.typography.titleLarge)
            Text(tr("outreach.newDraft.subtitle"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            nd.errorKey?.let { Text(tr(it, *nd.errorArgs.toList().toTypedArray()), color = MaterialTheme.colorScheme.error) }
            SelectField(tr("outreach.newDraft.platform"), PLATFORMS, nd.platform, { platformNames[it] ?: it }, { p -> p?.let { v -> vm.editNewDraft { it.copy(platform = v) } } }, enabled = on)
            if (nd.platform == "internal") Text(tr("outreach.newDraft.notShipped", "platform" to (platformNames[nd.platform] ?: nd.platform)), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            SelectField(tr("outreach.newDraft.action"), actions.keys.toList(), nd.action, { actions[it] ?: it }, { a -> a?.let { v -> vm.editNewDraft { it.copy(action = v) } } }, enabled = on)
            OutlinedTextField(nd.url, { v -> vm.editNewDraft { it.copy(url = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.newDraft.targetUrl")) }, singleLine = true, enabled = on)
            OutlinedButton(onClick = { vm.scout() }, enabled = on && nd.url.isNotBlank()) {
                if (nd.scouting) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Text(tr("outreach.newDraft.scoutTooltip"))
            }
            OutlinedTextField(nd.threadId, { v -> vm.editNewDraft { it.copy(threadId = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.newDraft.threadId")) },
                placeholder = { Text(tr("outreach.newDraft.threadIdPlaceholder")) }, singleLine = true, enabled = on)
            OutlinedTextField(nd.context, { v -> vm.editNewDraft { it.copy(context = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.newDraft.context")) },
                placeholder = { Text(tr("outreach.newDraft.contextPlaceholder")) }, minLines = 3, enabled = on)
            SelectField(tr("outreach.drafting.tone"), TONES, nd.tone, { toneNames[it] ?: it }, { t -> t?.let { v -> vm.editNewDraft { it.copy(tone = v) } } }, enabled = on)
            OutlinedButton(onClick = { vm.seed() }, enabled = on) {
                if (nd.busy) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Text(tr("outreach.newDraft.draftWithLlm"))
            }
            Text(tr("outreach.newDraft.draftTooltip"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            nd.grade?.let { Text(tr("outreach.newDraft.grade", "grade" to String.format(java.util.Locale.ROOT, "%.2f", it)), style = MaterialTheme.typography.labelMedium) }
            nd.seededId?.let { Text(tr("outreach.newDraft.seeded", "id" to it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            OutlinedTextField(nd.body, { v -> vm.editNewDraft { it.copy(body = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("outreach.newDraft.body")) },
                placeholder = { Text(tr("outreach.newDraft.bodyPlaceholder")) }, minLines = 5, enabled = on,
                supportingText = { Text(tr("outreach.newDraft.chars", "count" to nd.body.length)) })
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                TextButton(onClick = { vm.closeNewDraft() }, enabled = on) { Text(tr("outreach.newDraft.cancel")) }
                Button(onClick = { vm.saveNewDraft() }, enabled = on) { Text(if (nd.seededId != null) tr("outreach.newDraft.saveSeeded") else tr("outreach.newDraft.save")) }
            }
        }
    }
}
