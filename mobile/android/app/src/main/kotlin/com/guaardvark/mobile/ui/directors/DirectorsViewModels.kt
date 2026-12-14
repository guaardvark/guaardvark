package com.guaardvark.mobile.ui.directors

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.ApproveStoryboardBody
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.MusicVideoDto
import com.guaardvark.mobile.net.ProductionDto
import com.guaardvark.mobile.net.ProductionSummaryDto
import com.guaardvark.mobile.net.RegenerateShotBody
import com.guaardvark.mobile.net.SubjectDto
import com.guaardvark.mobile.net.castingRefusal
import com.guaardvark.mobile.net.flaggedShots
import com.guaardvark.mobile.ui.common.PullRefresh
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import javax.inject.Inject

/** A message for the person: the machine's own words, or a web UI key to word it. */
data class DirectorMessage(val text: String? = null, val key: String? = null, val args: Map<String, Any?> = emptyMap(), val warning: Boolean = false)

/** The web UI's dispatchWarning (api/taskQueue.js): a step saved but not queued. */
internal fun dispatchWarning(o: JsonObject?): String? =
    if ((o?.get("dispatched") as? JsonPrimitive)?.contentOrNull == "false") (o["warning"] as? JsonPrimitive)?.contentOrNull else null

/** The poll both pages use while something runs (FilmCrewPage.jsx, MusicVideoPage.jsx POLL_MS). */
const val DIRECTOR_POLL_MS = 5_000L

abstract class DirectorViewModel(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    protected var machine: SavedMachine? = null
    private var poll: Job? = null

    protected suspend fun client(): GxClient? {
        val m = machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { machine = it } ?: return null
        return connections.client(m)
    }

    fun machineId(): String? = machine?.id

    fun clientNow(): GxClient? = machine?.let { connections.client(it) }

    protected abstract suspend fun tick(c: GxClient, first: Boolean)

    /** What a pull reads: everything a first read does. */
    protected open suspend fun readAll(c: GxClient) = tick(c, first = true)

    private var active = false
    val pulls = PullRefresh(viewModelScope)

    /** Reads while shown; [tick] decides what to re-read. */
    fun setActive(active: Boolean) {
        this.active = active
        poll?.cancel()
        if (!active) return
        poll = viewModelScope.launch {
            val c = client() ?: return@launch
            var first = true
            while (true) {
                tick(c, first)
                first = false
                delay(DIRECTOR_POLL_MS)
            }
        }
    }

    /**
     * Pull to refresh: the list and the run shown, read now. The timed read waits while it runs
     * and starts its count again after, so the machine is not asked twice at once.
     */
    fun pull() = pulls.pull {
        val c = client() ?: return@pull
        poll?.cancel()
        try {
            readAll(c)
        } finally {
            if (active) {
                poll?.cancel()
                poll = viewModelScope.launch {
                    while (true) {
                        delay(DIRECTOR_POLL_MS)
                        tick(c, false)
                    }
                }
            }
        }
    }
}

data class FilmCrewUiState(
    val list: List<ProductionSummaryDto> = emptyList(),
    val listError: GxError? = null,
    val selected: Int? = null,
    val detail: ProductionDto? = null,
    val subjects: List<SubjectDto>? = null,
    val busy: Boolean = false,
    val message: DirectorMessage? = null,
    /** Set by a 409 from approve: the flagged shots to confirm. */
    val confirmFlagged: List<String>? = null,
    val refusal: GxError.Refused? = null,
)

/**
 * FilmCrewPage.jsx on the phone: follow a production and pass its two gates, casting and the
 * storyboard. Casting choices (which LoRA, photos, training) stay in the web UI; the phone
 * confirms casting once every subject is ready, as CastingPanel.jsx's button does.
 */
@HiltViewModel
class FilmCrewViewModel @Inject constructor(store: MachineStore, connections: Connections) : DirectorViewModel(store, connections) {
    private val _state = MutableStateFlow(FilmCrewUiState())
    val state: StateFlow<FilmCrewUiState> = _state.asStateFlow()

    override suspend fun tick(c: GxClient, first: Boolean) {
        val d = _state.value.detail
        if (first || d == null || d.active) {
            try {
                _state.update { it.copy(list = c.on(c.directors, "/api/production") { productions() }.productions, listError = null) }
            } catch (e: GxError) {
                _state.update { it.copy(listError = e) }
            }
        }
        val id = _state.value.selected ?: return
        if (first || d == null || d.active) loadDetail(c, id)
    }

    private suspend fun loadDetail(c: GxClient, id: Int) {
        try {
            val p = c.on(c.directors, "/api/production/$id") { production(id) }
            if (_state.value.selected != id) return
            _state.update { it.copy(detail = p) }
            if (p.currentStage == "casting") {
                val s = c.on(c.directors, "/api/production/$id/subjects") { subjects(id) }.subjects
                _state.update { it.copy(subjects = s) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(message = DirectorMessage(key = "filmCrew.page.detailFailed", warning = true)) }
        }
    }

    fun select(id: Int?) {
        _state.update { it.copy(selected = id, detail = null, subjects = null, message = null, confirmFlagged = null, refusal = null) }
        if (id != null) viewModelScope.launch { client()?.let { loadDetail(it, id) } }
    }

    fun clearMessage() = _state.update { it.copy(message = null, refusal = null) }

    fun dismissFlagged() = _state.update { it.copy(confirmFlagged = null) }

    private fun gate(failKey: String, block: suspend (GxClient, Int) -> Unit) = viewModelScope.launch {
        val c = client() ?: return@launch
        val id = _state.value.selected ?: return@launch
        _state.update { it.copy(busy = true, message = null, refusal = null) }
        try {
            block(c, id)
        } catch (e: GxError.Refused) {
            _state.update { it.copy(refusal = e) }
        } catch (e: GxError) {
            val text = (e as? GxError.Server)?.serverMessage
            _state.update { it.copy(message = DirectorMessage(text = text, key = failKey.takeIf { text == null }, warning = true)) }
        } finally {
            _state.update { it.copy(busy = false) }
            loadDetail(c, id)
        }
    }

    /** POST casting/confirm; a 400 lists the subjects still to cast, as CastingPanel.jsx shows them. */
    fun confirmCasting() = gate("filmCrew.casting.confirmFailed") { c, id ->
        try {
            val r = c.on(c.directors, "/api/production/$id/casting/confirm") { confirmCasting(id) }
            dispatchWarning(r)?.let { w -> _state.update { it.copy(message = DirectorMessage(text = w, warning = true)) } }
        } catch (e: GxError.Server) {
            _state.update { it.copy(message = DirectorMessage(text = castingRefusal(e).ifBlank { null }, key = "filmCrew.casting.confirmFailed", warning = true)) }
        }
    }

    /**
     * Approve & Render. With flagged shots on screen the person is asked first (StoryboardGrid's
     * dialog); [confirmFlagged] is sent only from that dialog's Render anyway.
     */
    fun approve(confirmFlagged: Boolean) {
        val flagged = _state.value.detail?.shots.orEmpty().filter { it.curatorFlagged }
        if (!confirmFlagged && flagged.isNotEmpty()) {
            _state.update { it.copy(confirmFlagged = flagged.map { s -> "${s.sceneNumber}/${s.shotNumber}" }) }
            return
        }
        _state.update { it.copy(confirmFlagged = null) }
        gate("filmCrew.page.approveFailed") { c, id ->
            try {
                val r = c.on(c.directors, "/api/production/$id/storyboard/approve") { approveStoryboard(id, ApproveStoryboardBody(confirmFlagged)) }
                dispatchWarning(r)?.let { w -> _state.update { it.copy(message = DirectorMessage(text = w, warning = true)) } }
            } catch (e: GxError) {
                val flaggedNow = flaggedShots(e)
                if (flaggedNow.isEmpty()) throw e
                _state.update { it.copy(message = DirectorMessage(key = "filmCrew.page.flaggedOnApprove", args = mapOf("count" to flaggedNow.size), warning = true)) }
            }
        }
    }

    /** One frame back for a new draw: the storyboard gate's "no" (regenerate_shot). */
    fun regenerate(shotId: Int, prompt: String?) = gate("filmCrew.storyboard.regenFailed") { c, id ->
        val r = c.on(c.directors, "/api/production/$id/storyboard/shot/$shotId/regenerate") { regenerateShot(id, shotId, RegenerateShotBody(prompt?.takeIf { it.isNotBlank() })) }
        dispatchWarning(r)?.let { w -> _state.update { it.copy(message = DirectorMessage(text = w, warning = true)) } }
    }

    fun retry() = gate("filmCrew.page.retryFailed") { c, id ->
        val r = c.on(c.directors, "/api/production/$id/retry") { retryProduction(id) }
        dispatchWarning(r)?.let { w -> _state.update { it.copy(message = DirectorMessage(text = w, warning = true)) } }
    }
}

data class MusicVideoUiState(
    val list: List<MusicVideoDto> = emptyList(),
    val listError: GxError? = null,
    val selected: Int? = null,
    val detail: MusicVideoDto? = null,
    val busy: Boolean = false,
    val message: DirectorMessage? = null,
    val refusal: GxError.Refused? = null,
)

/**
 * MusicVideoPage.jsx's gates on the phone: approve the plan (the cost gate), cancel, and keep or
 * re-render a cut the quality check held. Plan editing and storyboards stay in the web UI.
 */
@HiltViewModel
class MusicVideoViewModel @Inject constructor(store: MachineStore, connections: Connections) : DirectorViewModel(store, connections) {
    private val _state = MutableStateFlow(MusicVideoUiState())
    val state: StateFlow<MusicVideoUiState> = _state.asStateFlow()

    // The page polls the list and the selected video every POLL_MS while it is open.
    override suspend fun tick(c: GxClient, first: Boolean) {
        try {
            val l = c.on(c.directors, "/api/music-video") { musicVideos() }.musicVideos
            _state.update { s -> s.copy(list = l, listError = null, detail = s.selected?.let { id -> l.firstOrNull { it.id == id } } ?: s.detail) }
        } catch (e: GxError) {
            _state.update { it.copy(listError = e) }
        }
    }

    fun select(id: Int?) {
        _state.update { s -> s.copy(selected = id, detail = id?.let { i -> s.list.firstOrNull { it.id == i } }, message = null, refusal = null) }
        if (id != null) viewModelScope.launch { client()?.let { readDetail(it, id) } }
    }

    private suspend fun readDetail(c: GxClient, id: Int) {
        runCatching { c.on(c.directors, "/api/music-video/$id") { musicVideo(id) } }.getOrNull()
            ?.let { d -> if (_state.value.selected == id) _state.update { it.copy(detail = d) } }
    }

    /** The list, and the video shown read in full as opening it does. */
    override suspend fun readAll(c: GxClient) {
        tick(c, first = true)
        _state.value.selected?.let { readDetail(c, it) }
    }

    fun clearMessage() = _state.update { it.copy(message = null, refusal = null) }

    private fun act(failKey: String, block: suspend (GxClient, Int) -> MusicVideoDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        val id = _state.value.selected ?: return@launch
        _state.update { it.copy(busy = true, message = null, refusal = null) }
        try {
            val d = block(c, id)
            // approve and a held cut's keep or re-render answer the video itself with dispatched: false and the warning.
            _state.update { s -> s.copy(detail = d, message = d.unqueuedWarning?.let { DirectorMessage(text = it, warning = true) } ?: s.message) }
        } catch (e: GxError.Refused) {
            _state.update { it.copy(refusal = e) }
        } catch (e: GxError) {
            val text = (e as? GxError.Server)?.serverMessage
            _state.update { it.copy(message = DirectorMessage(text = text, key = failKey.takeIf { text == null }, warning = true)) }
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }

    fun approve() = act("musicVideo.page.approveFailed") { c, id -> c.on(c.directors, "/api/music-video/$id/approve") { approveMusicVideo(id) } }

    /** After the page's confirmation (cancelAnalysisConfirm / cancelGenerationConfirm). */
    fun cancel() = act("musicVideo.page.cancelFailed") { c, id -> c.on(c.directors, "/api/music-video/$id/cancel") { cancelMusicVideo(id) } }

    fun keepCut(idx: Int) = act("musicVideo.page.approveFailed") { c, id -> c.on(c.directors, "/api/music-video/$id/cut/$idx/approve") { approveCut(id, idx) } }

    fun rerenderCut(idx: Int) = act("musicVideo.page.rerenderFailed") { c, id -> c.on(c.directors, "/api/music-video/$id/cut/$idx/rerender") { rerenderCut(id, idx) } }

    /** A step the machine may save without queuing: the video, and the warning shown when it was not queued. */
    private fun dispatched(o: JsonObject): MusicVideoDto {
        dispatchWarning(o)?.let { w -> _state.update { it.copy(message = DirectorMessage(text = w, warning = true)) } }
        return GxJson.decodeFromJsonElement(MusicVideoDto.serializer(), o)
    }

    /** Continue & Analyze, and Retry Analysis. */
    fun analyze() = act("musicVideo.page.analysisStartFailed") { c, id -> dispatched(c.on(c.directors, "/api/music-video/$id/analyze") { analyzeMusicVideo(id) }) }

    /** Edit & Re-render Changes, after the page's reviseConfirm. */
    fun revise() = act("musicVideo.page.reviseFailed") { c, id -> c.on(c.directors, "/api/music-video/$id/revise") { reviseMusicVideo(id) } }

    /** Re-render Everything, after the page's replanConfirm. */
    fun replan() = act("musicVideo.detail.replanFailed") { c, id -> dispatched(c.on(c.directors, "/api/music-video/$id/replan") { replanMusicVideo(id) }) }

    /** Assemble again: the clips are rendered but the finished video is missing or failed to assemble. */
    fun reassemble() = act("musicVideo.page.reassembleFailed") { c, id -> dispatched(c.on(c.directors, "/api/music-video/$id/reassemble") { reassembleMusicVideo(id) }) }

    fun rename(name: String) {
        val next = name.trim()
        if (next.isEmpty() || next == _state.value.detail?.name) return
        act("musicVideo.page.renameFailed") { c, id ->
            c.on(c.directors, "/api/music-video/$id") { updateMusicVideo(id, JsonObject(mapOf("name" to JsonPrimitive(next)))) }
        }
    }

    /** Remove from log, after the page's removeConfirm: the entry goes, a rendered file stays. */
    fun delete(id: Int) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = true, message = null, refusal = null) }
        try {
            c.on(c.directors, "/api/music-video/$id") { deleteMusicVideo(id) }
            if (_state.value.selected == id) _state.update { it.copy(selected = null, detail = null) }
            _state.update { s -> s.copy(list = s.list.filterNot { it.id == id }) }
        } catch (e: GxError.Refused) {
            _state.update { it.copy(refusal = e) }
        } catch (e: GxError) {
            val text = (e as? GxError.Server)?.serverMessage
            _state.update { it.copy(message = DirectorMessage(text = text, key = "musicVideo.page.deleteFailed".takeIf { text == null }, warning = true)) }
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }
}
