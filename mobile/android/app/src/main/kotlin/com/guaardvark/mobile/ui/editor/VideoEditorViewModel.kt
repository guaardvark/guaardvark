package com.guaardvark.mobile.ui.editor

import android.content.Context
import android.net.Uri
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.net.BinClip
import com.guaardvark.mobile.net.EditorMeta
import com.guaardvark.mobile.net.EditorProjectSummaryDto
import com.guaardvark.mobile.net.EditorWork
import com.guaardvark.mobile.net.GateDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.MediaRowDto
import com.guaardvark.mobile.net.PlanResult
import com.guaardvark.mobile.net.PlanStatus
import com.guaardvark.mobile.net.RecipeDto
import com.guaardvark.mobile.net.TextElement
import com.guaardvark.mobile.net.UploadTarget
import com.guaardvark.mobile.net.parseEditorProject
import com.guaardvark.mobile.net.parsePlanJob
import com.guaardvark.mobile.net.planStatusOf
import com.guaardvark.mobile.net.uploadFile
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import javax.inject.Inject

/** usePlanJob.js's state: the stage is the server's message, else one of the page's own (videoEditor.plan.stage.*). */
data class PlanUi(
    val status: PlanStatus = PlanStatus.IDLE,
    val jobId: String? = null,
    val progress: Double = 0.0,
    val stageText: String? = null,
    val stageKey: String = "idle",
    /** The failure in the machine's words, or a page key (videoEditor.plan.stage.failed, pollFailed). */
    val errorText: String? = null,
    val errorKey: String? = null,
    val startedAt: Long? = null,
    val finishedAt: Long? = null,
)

/** What New or Open waits on while unsaved changes are confirmed (videoEditor.page.discardConfirm). */
sealed interface Discard {
    data object New : Discard
    data class Open(val id: String) : Discard
}

data class EditorUiState(
    val loaded: Boolean = false,
    val loadError: GxError? = null,
    val meta: EditorMeta? = null,
    val work: EditorWork = EditorWork(),
    val dirty: Boolean = false,
    val saving: Boolean = false,
    val lastSaved: Long? = null,
    val videos: List<MediaRowDto> = emptyList(),
    val audio: List<MediaRowDto> = emptyList(),
    val images: List<MediaRowDto> = emptyList(),
    val loadingMedia: Boolean = false,
    val recipes: List<RecipeDto> = emptyList(),
    val plan: PlanUi = PlanUi(),
    val rendering: Boolean = false,
    /** The rendered .mp4 and the .mlt beside it, from compose-arrangement's answer. */
    val render: PlayableFile? = null,
    val mltPath: String? = null,
    val quickPending: Boolean = false,
    val gate: GateDto? = null,
    val clipHashes: Map<Int, String> = emptyMap(),
    val rescanning: String? = null,
    val error: GxError? = null,
    /** A page message (videoEditor.page.*, videoEditor.drop.uploadFailed) shown with [error]'s text when there is one. */
    val errorKey: String? = null,
    val projects: List<EditorProjectSummaryDto>? = null,
    val currentProjectId: String? = null,
    val projectsLoading: Boolean = false,
    val projectsError: GxError? = null,
    val deletingId: String? = null,
    val confirmDiscard: Discard? = null,
    val uploading: Float? = null,
    val undoDepth: Int = 0,
) {
    val planResult: PlanResult? get() = work.plan
    val canPlan: Boolean get() = work.canPlan && !plan.status.active
    val gpuBusy: Boolean get() = gate?.busy == true

    /** The preview: the render when there is one, else the first bin clip (VideoEditorPage.jsx:previewVideoUrl). */
    val preview: PlayableFile?
        get() = render ?: work.bin.firstOrNull()?.let { c -> c.documentId?.let { PlayableFile(it, c.filename, c.kind) } }

    /** The Art Director's read of a clip with the person's overrides on top (selectedClipAnalysis). */
    fun analysis(clipId: String): JsonObject? {
        val base = planResult?.analysis(clipId) ?: return null
        return JsonObject(base + (work.clipOverrides[clipId] ?: emptyMap()))
    }
}

/**
 * VideoEditorPage.jsx on the phone. The project's draft autosaves 800 ms after each change, as
 * the page does; Save promotes it. Plan runs the plugin's auto-edit and Art Director and is
 * followed every second; Render writes the .mlt and .mp4 and waits for them; Quick Render chains
 * the two. Render waits while the graphics card is held (the page's useJobsGate).
 */
@HiltViewModel
class VideoEditorViewModel @Inject constructor(
    @ApplicationContext context: Context,
    store: MachineStore,
    connections: Connections,
) : EditorViewModelBase(context, store, connections) {
    private val _state = MutableStateFlow(EditorUiState())
    val state: StateFlow<EditorUiState> = _state.asStateFlow()

    private var autosave: Job? = null
    private var planPoll: Job? = null
    private var gatePoll: Job? = null
    private var loadToken = 0
    /** The editable JSON last written, so a change back to it is not an edit (the page's baseline). */
    private var baseline: String? = null
    private val history = ArrayDeque<Pair<List<BinClip>, List<TextElement>>>()

    init {
        loadCurrent()
        loadMedia()
        loadRecipes()
    }

    // ---- loading ---------------------------------------------------------------------------

    fun loadCurrent() = viewModelScope.launch {
        val c = client() ?: run { _state.update { it.copy(loaded = true) }; return@launch }
        val token = ++loadToken
        try {
            val p = c.on(c.editor, "/api/video-editor/projects/current") { currentProject() }
            if (token == loadToken) applyProject(p)
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            _state.update { it.copy(loaded = true, loadError = e) }
        }
    }

    fun loadMedia() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(loadingMedia = true) }
        try {
            // In a scope of their own, so a failed read is thrown here rather than failing the view model's scope.
            val (vv, aa, ii) = kotlinx.coroutines.coroutineScope {
                val v = async { c.on(c.editor, "/api/video-overlay/videos") { videos() }.data?.videos.orEmpty() }
                val a = async { c.on(c.editor, "/api/video-overlay/audio-library") { audio() }.data?.audio.orEmpty() }
                val i = async { c.on(c.editor, "/api/video-overlay/image-library") { images() }.data?.images.orEmpty() }
                Triple(v.await(), a.await(), i.await())
            }
            _state.update { it.copy(videos = vv, audio = aa, images = ii, loadingMedia = false) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            _state.update { it.copy(loadingMedia = false, error = e, errorKey = "videoEditor.page.mediaLoadFailed") }
        }
    }

    private fun loadRecipes() = viewModelScope.launch {
        val c = client() ?: return@launch
        runCatching { c.on(c.editor, "/api/video-editor/recipes") { recipes() }.recipes }
            .onSuccess { r -> _state.update { it.copy(recipes = r) } }
    }

    /** loadProjectPayload: the project's work, its restored plan, no render or Quick Render carried over. */
    private fun applyProject(p: JsonObject) {
        val (work, meta) = parseEditorProject(p)
        planPoll?.cancel()
        autosave?.cancel()
        history.clear()
        baseline = encode(work)
        _state.update {
            it.copy(
                loaded = true, loadError = null, meta = meta, work = work, dirty = meta.isDirty, saving = false,
                plan = if (work.planResult != null) PlanUi(status = PlanStatus.DONE, progress = 1.0, stageKey = "restored", finishedAt = now()) else PlanUi(),
                render = null, mltPath = null, quickPending = false, rescanning = null, undoDepth = 0,
            )
        }
    }

    // ---- the gate: read while the screen is shown --------------------------------------

    fun setActive(active: Boolean) {
        gatePoll?.cancel()
        if (!active) return
        gatePoll = viewModelScope.launch {
            val c = client() ?: return@launch
            while (true) {
                runCatching { c.on(c.editor, "/api/jobs/gate") { gate() } }.onSuccess { g -> _state.update { it.copy(gate = g) } }
                delay(GATE_POLL_MS)
            }
        }
    }

    // ---- edits -----------------------------------------------------------------------------

    /** Applies [change] to the work; a timeline change can be undone, and any change autosaves. */
    private fun edit(timeline: Boolean, change: (EditorWork) -> EditorWork) {
        val before = _state.value.work
        val after = change(before)
        if (after == before) return
        if (timeline) {
            history.addLast(before.bin to before.textElements)
            while (history.size > HISTORY) history.removeFirst()
        }
        _state.update { it.copy(work = after, undoDepth = history.size) }
        scheduleAutosave()
    }

    /** usePlanJob.js:clearResult: the arrangement no longer matches the bin. */
    private fun EditorWork.cleared(): EditorWork = copy(planResult = null)

    private fun clearPlanUi() = _state.update {
        if (it.plan.status.active) it else it.copy(plan = PlanUi())
    }

    fun undo() {
        val (bin, texts) = history.removeLastOrNull() ?: return
        _state.update { it.copy(work = it.work.copy(bin = bin, textElements = texts), undoDepth = history.size) }
        scheduleAutosave()
    }

    fun addMedia(item: MediaRowDto, kind: String) {
        if (_state.value.work.bin.any { it.documentId == item.id }) return
        edit(true) { w -> w.copy(bin = w.bin + BinClip.of(item.id, item.filename, kind)).cleared() }
        clearPlanUi()
    }

    fun removeClip(clipId: String) {
        edit(true) { w -> w.copy(bin = w.bin.filterNot { it.clipId == clipId }).cleared() }
        clearPlanUi()
    }

    /** One audio clip is the master soundtrack; turning one on turns the others off. */
    fun setMaster(clipId: String, on: Boolean) {
        edit(true) { w ->
            w.copy(bin = w.bin.map { c -> if (c.clipId == clipId) c.withMaster(on) else if (on && c.isMasterSong) c.withMaster(false) else c }).cleared()
        }
        clearPlanUi()
    }

    fun setVolume(clipId: String, v: Double) = edit(true) { w -> w.copy(bin = w.bin.map { if (it.clipId == clipId) it.withVolume(v) else it }) }

    fun setScanMode(mode: String) {
        edit(false) { it.copy(scanMode = mode).cleared() }
        clearPlanUi()
    }

    fun setRecipe(name: String) {
        edit(false) { it.copy(styleRecipeName = name).cleared() }
        clearPlanUi()
    }

    /** Director's Notes: a patch on the Art Director's read, used by the next Plan. */
    fun override(clipId: String, key: String, value: JsonElement) = edit(false) { w ->
        val cur = w.clipOverrides[clipId] ?: JsonObject(emptyMap())
        w.copy(clipOverrides = w.clipOverrides + (clipId to JsonObject(cur + (key to value))))
    }

    fun updateText(id: String, vararg patch: Pair<String, JsonElement>) = edit(true) { w ->
        w.copy(textElements = w.textElements.map { if (it.id == id) it.patch(*patch) else it })
    }

    fun deleteText(id: String) = edit(true) { w -> w.copy(textElements = w.textElements.filterNot { it.id == id }) }

    // ---- saving ----------------------------------------------------------------------------

    private fun encode(w: EditorWork) = GxJson.encodeToString(JsonObject.serializer(), w.editable())

    /** The page's debounced autosave: the draft of this project only, never its saved file. */
    private fun scheduleAutosave() {
        val pid = _state.value.meta?.id ?: return
        val editable = _state.value.work.editable()
        val serialized = GxJson.encodeToString(JsonObject.serializer(), editable)
        // A change back to what was last written (an undo) must not let the pending write go out.
        autosave?.cancel()
        if (serialized == baseline) return
        _state.update { it.copy(dirty = true) }
        autosave = viewModelScope.launch {
            delay(AUTOSAVE_MS)
            val c = client() ?: return@launch
            _state.update { it.copy(saving = true) }
            var ownsFlag = true
            try {
                c.on(c.editor, "/api/video-editor/projects/$pid/draft") { saveDraft(pid, editable) }
                if (_state.value.meta?.id == pid) {
                    baseline = serialized
                    _state.update { it.copy(lastSaved = now()) }
                }
            } catch (e: CancellationException) {
                // Whoever cancelled this write (Save, a newer edit, another project) owns the saving flag now.
                ownsFlag = false
                throw e
            } catch (_: GxError) {
                // The page only logs a failed autosave; the edit stays marked unsaved.
            } finally {
                if (ownsFlag) _state.update { it.copy(saving = false) }
            }
        }
    }

    fun save() = viewModelScope.launch {
        val s = _state.value
        val pid = s.meta?.id ?: return@launch
        val c = client() ?: return@launch
        autosave?.cancel()
        _state.update { it.copy(saving = true) }
        try {
            val editable = s.work.editable()
            val saved = c.on(c.editor, "/api/video-editor/projects/$pid") { saveProject(pid, editable) }
            baseline = GxJson.encodeToString(JsonObject.serializer(), editable)
            val name = (saved["name"] as? JsonPrimitive)?.contentOrNull ?: s.meta.name
            _state.update { it.copy(meta = it.meta?.copy(name = name), dirty = false, lastSaved = now()) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            fail(e, "videoEditor.page.saveFailed")
        } finally {
            _state.update { it.copy(saving = false) }
        }
    }

    fun saveAs(name: String) = viewModelScope.launch {
        val s = _state.value
        val pid = s.meta?.id ?: return@launch
        val c = client() ?: return@launch
        clearError()
        try {
            val editable = s.work.editable()
            val body = buildJsonObject { put("name", name); put("editable", editable) }
            val np = c.on(c.editor, "/api/video-editor/projects/$pid/save-as") { saveProjectAs(pid, body) }
            autosave?.cancel()
            baseline = GxJson.encodeToString(JsonObject.serializer(), editable)
            val id = (np["id"] as? JsonPrimitive)?.contentOrNull
            val shown = (np["name"] as? JsonPrimitive)?.contentOrNull ?: name
            _state.update { it.copy(meta = EditorMeta(id, shown, false), dirty = false, lastSaved = now()) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            fail(e, "videoEditor.page.saveAsFailed")
        }
    }

    fun rename(name: String) = viewModelScope.launch {
        val pid = _state.value.meta?.id ?: run { _state.update { it.copy(meta = it.meta?.copy(name = name)) }; return@launch }
        val c = client() ?: return@launch
        try {
            val r = c.on(c.editor, "/api/video-editor/projects/$pid") { renameProject(pid, buildJsonObject { put("name", name) }) }
            val shown = (r["name"] as? JsonPrimitive)?.contentOrNull ?: name
            _state.update { it.copy(meta = it.meta?.copy(name = shown)) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            fail(e, "videoEditor.page.renameFailed")
        }
    }

    // ---- New and Open, with the unsaved-changes question -----------------------------------

    fun requestNew() = if (_state.value.dirty) _state.update { it.copy(confirmDiscard = Discard.New) } else doNew()

    fun requestOpen(id: String) = if (_state.value.dirty) _state.update { it.copy(confirmDiscard = Discard.Open(id)) } else doOpen(id)

    fun confirmDiscard() {
        when (val d = _state.value.confirmDiscard) {
            Discard.New -> doNew()
            is Discard.Open -> doOpen(d.id)
            null -> Unit
        }
        _state.update { it.copy(confirmDiscard = null) }
    }

    fun cancelDiscard() = _state.update { it.copy(confirmDiscard = null) }

    private fun doNew() {
        viewModelScope.launch {
            val c = client() ?: return@launch
            clearError()
            val token = ++loadToken
            try {
                val p = c.on(c.editor, "/api/video-editor/projects") { createProject(buildJsonObject { put("name", "Untitled") }) }
                if (token == loadToken) applyProject(p)
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                fail(e, "videoEditor.page.createFailed")
            }
        }
    }

    private fun doOpen(id: String) {
        viewModelScope.launch {
            val c = client() ?: return@launch
            clearError()
            val token = ++loadToken
            try {
                val p = c.on(c.editor, "/api/video-editor/projects/$id") { openProject(id) }
                if (token == loadToken) applyProject(p)
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                fail(e, "videoEditor.page.openFailed")
            }
        }
    }

    fun loadProjects() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(projectsLoading = true, projectsError = null) }
        try {
            val l = c.on(c.editor, "/api/video-editor/projects") { projects() }
            _state.update { it.copy(projects = l.projects, currentProjectId = l.currentId, projectsLoading = false) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            _state.update { it.copy(projects = emptyList(), projectsLoading = false, projectsError = e) }
        }
    }

    fun deleteProject(id: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(deletingId = id, projectsError = null) }
        try {
            c.on(c.editor, "/api/video-editor/projects/$id") { deleteProject(id) }
            loadProjects().join()
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            _state.update { it.copy(projectsError = e) }
        } finally {
            _state.update { it.copy(deletingId = null) }
        }
    }

    // ---- Plan, Render, Quick Render ----------------------------------------------------

    fun plan() {
        val s = _state.value
        if (!s.canPlan) return
        clearError()
        _state.update { it.copy(render = null, mltPath = null) }
        val request = s.work.planRequest()
        planPoll?.cancel()
        // usePlanJob.js:start begins from nothing: the old arrangement goes until the new one is in.
        edit(false) { it.cleared() }
        _state.update { it.copy(plan = PlanUi(status = PlanStatus.SUBMITTING, stageKey = "submitting", startedAt = now())) }
        planPoll = viewModelScope.launch {
            val c = client() ?: run { _state.update { it.copy(plan = PlanUi(), quickPending = false) }; return@launch }
            val jobId = try {
                val r = c.on(c.editor, "/api/video-editor/plan") { plan(request) }
                val id = (r["job_id"] as? JsonPrimitive)?.contentOrNull
                val st = planStatusOf((r["status"] as? JsonPrimitive)?.contentOrNull ?: "queued")
                val msg = (r["message"] as? JsonPrimitive)?.contentOrNull
                _state.update { it.copy(plan = it.plan.copy(status = st, jobId = id, progress = 0.0, stageText = msg, stageKey = "queued")) }
                id
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                planFailed(e.machineText(), "videoEditor.plan.stage.failed")
                return@launch
            } ?: return@launch
            follow(c, jobId)
        }
    }

    private suspend fun follow(c: GxClient, jobId: String) {
        while (true) {
            delay(PLAN_POLL_MS)
            try {
                val job = parsePlanJob(c.on(c.editor, "/api/video-editor/jobs/$jobId") { planJob(jobId) })
                val st = planStatusOf(job.status)
                _state.update { s ->
                    val p = s.plan
                    s.copy(
                        plan = p.copy(
                            status = st,
                            progress = job.progress ?: p.progress,
                            stageText = job.message ?: if (st == PlanStatus.DONE || st == PlanStatus.FAILED) null else p.stageText,
                            stageKey = when (st) { PlanStatus.DONE -> "ready"; PlanStatus.FAILED -> "failed"; else -> p.stageKey },
                            errorText = if (st == PlanStatus.FAILED) job.error else null,
                            errorKey = if (st == PlanStatus.FAILED && job.error == null) "videoEditor.plan.stage.failed" else null,
                            finishedAt = if (st == PlanStatus.DONE || st == PlanStatus.FAILED) now() else null,
                        ),
                    )
                }
                if (st == PlanStatus.DONE) {
                    edit(false) { it.copy(planResult = job.result) }
                    afterPlan(true)
                    return
                }
                if (st == PlanStatus.FAILED) {
                    afterPlan(false)
                    return
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                _state.update { it.copy(plan = it.plan.copy(stageText = null, stageKey = "waiting", errorText = e.machineText(), errorKey = "videoEditor.plan.pollFailed")) }
            }
        }
    }

    private fun planFailed(text: String?, key: String) {
        _state.update { it.copy(plan = it.plan.copy(status = PlanStatus.FAILED, stageText = null, stageKey = "failed", errorText = text, errorKey = key, progress = 0.0, finishedAt = now())) }
        afterPlan(false)
    }

    /** Quick Render goes on to Render once the plan is in, and stops when it failed. */
    private fun afterPlan(ok: Boolean) {
        if (!_state.value.quickPending) return
        _state.update { it.copy(quickPending = false) }
        if (ok) render()
    }

    fun quickRender() {
        val s = _state.value
        if (!s.canPlan || s.rendering || s.quickPending || s.gpuBusy) return
        _state.update { it.copy(quickPending = true) }
        plan()
    }

    fun render() {
        val s = _state.value
        val arrangement = s.planResult?.arrangement
        if (arrangement == null || s.planResult?.arranged.isNullOrEmpty()) {
            _state.update { it.copy(errorKey = "videoEditor.page.noArrangement", error = null) }
            return
        }
        if (s.rendering) return
        val song = s.work.masterSong
        val body = buildJsonObject {
            put("arrangement", arrangement)
            song?.documentId?.let { put("song_document_id", it) }
            put("audio_volume", song?.volume ?: 1.0)
            s.planResult?.songDuration?.let { put("song_duration_seconds", it) }
            put("fps_num", 30); put("fps_den", 1); put("width", 1920); put("height", 1080)
            put("render_mp4", true)
            put("register", true)
        }
        _state.update { it.copy(rendering = true, error = null, errorKey = null) }
        viewModelScope.launch {
            val c = client() ?: run { _state.update { it.copy(rendering = false) }; return@launch }
            try {
                val r = c.on(c.editor, "/api/video-editor/shotcut/compose-arrangement") { render(body) }
                _state.update { it.copy(rendering = false, render = renderedFile(r), mltPath = (r["mlt_path"] as? JsonPrimitive)?.contentOrNull) }
                loadMedia()
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                _state.update { it.copy(rendering = false) }
                fail(e, "videoEditor.page.renderFailed")
            }
        }
    }

    fun openInShotcut() = viewModelScope.launch {
        val path = _state.value.mltPath ?: return@launch
        val c = client() ?: return@launch
        try {
            c.on(c.editor, "/api/video-editor/open-in-shotcut") { openInShotcut(buildJsonObject { put("mlt_path", path) }) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            fail(e, "videoEditor.page.shotcutFailed")
        }
    }

    // ---- Director's Notes: frames and re-analysis --------------------------------------

    fun loadClipHash(documentId: Int) {
        if (_state.value.clipHashes.containsKey(documentId) || documentId in hashTried) return
        hashTried += documentId
        viewModelScope.launch {
            val c = client() ?: return@launch
            runCatching { c.on(c.editor, "/api/video-editor/vision/clip-hash") { clipHash(buildJsonObject { put("document_id", documentId) }) } }
                .getOrNull()?.let { (it["hash"] as? JsonPrimitive)?.contentOrNull }
                ?.let { h -> _state.update { s -> s.copy(clipHashes = s.clipHashes + (documentId to h)) } }
        }
    }

    private val hashTried = mutableSetOf<Int>()

    fun reanalyze(clipId: String) {
        val s = _state.value
        val clip = s.work.bin.firstOrNull { it.clipId == clipId } ?: return
        val docId = clip.documentId ?: return
        _state.update { it.copy(rescanning = clipId, error = null, errorKey = null) }
        viewModelScope.launch {
            val c = client() ?: run { _state.update { it.copy(rescanning = null) }; return@launch }
            try {
                val body = buildJsonObject { put("document_id", docId); put("style_recipe_name", s.work.styleRecipeName); put("n_frames", 3) }
                val res = c.on(c.editor, "/api/video-editor/vision/rescan-clip") { rescanClip(body) }
                val analysis = res["analysis"] as? JsonObject ?: JsonObject(emptyMap())
                // The clip keeps the source path the plan knew it by, as the page merges it.
                val source = _state.value.planResult?.analysis(clipId)?.get("source_path") ?: analysis["source_path"]
                val merged = if (source != null) JsonObject(analysis + ("source_path" to source)) else analysis
                // A fresh read replaces the person's overrides for this clip.
                edit(false) { w ->
                    val plan = w.plan ?: return@edit w.copy(clipOverrides = w.clipOverrides - clipId)
                    w.copy(clipOverrides = w.clipOverrides - clipId, planResult = plan.withAnalysis(clipId, merged))
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                fail(e, "videoEditor.page.reanalyzeFailed")
            } finally {
                _state.update { it.copy(rescanning = null) }
            }
        }
    }

    // ---- uploads from the phone into the bin ----------------------------------------------

    /** useExternalDrop.js: each file goes to the Files folder for its kind, then into the bin. */
    fun upload(uris: List<Uri>) {
        if (uris.isEmpty() || _state.value.uploading != null) return
        viewModelScope.launch {
            val c = client() ?: return@launch
            _state.update { it.copy(uploading = 0f, error = null, errorKey = null) }
            val folders = mutableMapOf<String, String>()
            val added = mutableListOf<BinClip>()
            try {
                uris.forEachIndexed { idx, uri ->
                    val f = describe(context, uri)
                    val kind = kindForFile(f.name)
                    val folderName = FOLDER_FOR_KIND[kind] ?: "Videos"
                    val folderPath = folders[folderName] ?: ensureFolder(c, folderName).also { folders[folderName] = it }
                    val doc = c.uploadFile(f.name, f.mime, f.size, UploadTarget(folderPath = folderPath), { d, t ->
                        if (t != null && t > 0) _state.update { it.copy(uploading = (idx + d.toFloat() / t) / uris.size) }
                    }) { context.contentResolver.openInputStream(uri) ?: error("cannot read ${f.name}") }
                    doc.intId?.let { added += BinClip.of(it, doc.filename.ifEmpty { f.name }, kind) }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                fail(GxError.from(e), "videoEditor.drop.uploadFailed")
            }
            if (added.isNotEmpty()) {
                edit(true) { w ->
                    val have = w.bin.map { it.clipId }.toSet()
                    w.copy(bin = w.bin + added.filterNot { it.clipId in have }).cleared()
                }
                clearPlanUi()
                loadMedia()
            }
            _state.update { it.copy(uploading = null) }
        }
    }

    /** droppedFiles.js:ensureFolderPath for one folder at the top of Files: found by name, else made. */
    private suspend fun ensureFolder(c: GxClient, name: String): String {
        suspend fun find() = c.on(c.editor, "/api/files/browse") { folders() }.data?.folders?.firstOrNull { it.name == name }?.path
        find()?.let { return it }
        return try {
            c.on(c.editor, "/api/files/folder") { createFolder(buildJsonObject { put("name", name); put("parent_path", "/") }) }.data?.path
                ?: find() ?: name
        } catch (e: GxError.Server) {
            if (e.status != 409) throw e
            find() ?: throw e
        }
    }

    // ---- messages ----------------------------------------------------------------------

    private fun fail(e: GxError, key: String) = _state.update { it.copy(error = e, errorKey = key) }

    fun clearError() = _state.update { it.copy(error = null, errorKey = null) }

    override fun onCleared() {
        planPoll?.cancel()
        gatePoll?.cancel()
        super.onCleared()
    }

    companion object {
        /** usePlanJob.js polls every second; useJobsGate every four. */
        const val PLAN_POLL_MS = 1_000L
        const val GATE_POLL_MS = 4_000L
        const val AUTOSAVE_MS = 800L
        const val HISTORY = 50

        private val EXT_KIND = mapOf(
            "video" to setOf("mp4", "mov", "webm", "mkv", "avi", "m4v"),
            "audio" to setOf("mp3", "wav", "flac", "m4a", "aac", "ogg"),
            "image" to setOf("jpg", "jpeg", "png", "webp", "gif", "bmp"),
        )
        /** useExternalDrop.js:FOLDER_FOR_KIND */
        val FOLDER_FOR_KIND = mapOf("video" to "Videos", "audio" to "Audio", "image" to "Images")

        /** useExternalDrop.js:kindForFile, video when the extension says nothing. */
        fun kindForFile(name: String): String {
            val ext = name.substringAfterLast('.', "").lowercase()
            return EXT_KIND.entries.firstOrNull { ext in it.value }?.key ?: "video"
        }

        /** The rendered .mp4 among the Documents compose-arrangement registered (the .mlt is the other). */
        fun renderedFile(r: JsonObject): PlayableFile? {
            (r["rendered_mp4_doc_id"] as? JsonPrimitive)?.intOrNull?.let { id ->
                return PlayableFile(id, (r["rendered_mp4"] as? JsonPrimitive)?.contentOrNull?.substringAfterLast('/') ?: "render.mp4", "video")
            }
            val docs = (r["documents"] as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty()
            val mp4 = docs.firstOrNull { ((it["filename"] as? JsonPrimitive)?.contentOrNull ?: "").endsWith(".mp4", ignoreCase = true) } ?: return null
            val id = (mp4["id"] as? JsonPrimitive)?.intOrNull ?: return null
            val name = (mp4["filename"] as? JsonPrimitive)?.contentOrNull ?: "render.mp4"
            val stamp = (mp4["updated_at"] as? JsonPrimitive)?.contentOrNull ?: (mp4["uploaded_at"] as? JsonPrimitive)?.contentOrNull
            return PlayableFile(id, name, "video", stamp)
        }

        private fun now() = System.currentTimeMillis()
    }
}

/** The machine's words for a failure, when it sent any. */
internal fun GxError.machineText(): String? = when (this) {
    is GxError.Refused -> serverMessage
    is GxError.Server -> serverMessage
    else -> null
}
