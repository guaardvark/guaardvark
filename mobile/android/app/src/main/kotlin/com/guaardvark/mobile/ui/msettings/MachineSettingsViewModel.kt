package com.guaardvark.mobile.ui.msettings

import android.content.Context
import android.net.Uri
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.SecretStore
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.sj.arr
import com.guaardvark.mobile.net.sj.payload
import com.guaardvark.mobile.net.sj.str
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import javax.inject.Inject

/** The page's panels, in its one-column order, and what each reads when it opens. */
enum class Section(val titleKey: String, val helpKey: String?, val reads: List<String>) {
    GENERAL("settings.generalPanel.title", "settings.generalPanel.help", listOf(P.BRANDING, P.MUSIC_DIR, P.JOB_PRIORITY, P.PROFILE)),
    MODELS("settings.modelsPanel.title", "settings.modelsPanel.help", listOf(P.MODEL_LIST, P.MODEL, P.KEEP_READY, P.RENDER_CHAT, P.EMBED_LIST, P.EMBED_PROMPTS, P.RESOURCES)),
    CHAT("settings.chatPanel.title", "settings.chatPanel.help", listOf(P.RULES, P.THINKING, P.PLAN_MODE, P.WEB_ACCESS, P.CODE_NETWORK, P.RAG, P.BEHAVIOR)),
    GENERATION("settings.generationPanel.title", "settings.generationPanel.help", listOf(P.VERBATIM, P.MEDIA_MODELS, P.IMAGE_KEEP, P.IDENTITY, P.IMAGE_STATUS)),
    KNOWLEDGE("settings.knowledgePanel.title", "settings.knowledgePanel.help", listOf(P.PROFILES, P.PAUSED, P.RERANKER, P.DOCLING, P.AUTORESEARCH)),
    AGENTS("settings.agentsPanel.title", "settings.agentsPanel.help", listOf(P.CLAUDE, P.INBOUND, P.MEMORY_COUNT, P.CONFINE, P.MCP, P.DISPLAY)),
    SYNC("settings.syncPanel.title", "settings.syncPanel.help", listOf(P.IC_CONFIG, P.IC_PENDING)),
    ACCESS("settingsAccess.apiKey.title", "settingsAccess.apiKey.help", listOf(P.AUTH)),
    DATA("settings.dataPanel.title", "settings.dataPanel.help", listOf(P.BACKUPS, P.BACKUP_SETTINGS, P.INSTALL_COUNTER)),
    DANGER("settings.dangerPanel.title", "settings.dangerPanel.help", listOf(P.MEMORY_COUNT, P.PROFILES)),
    DEVELOPER("settings.developerPanel.title", "settings.developerPanel.help", listOf(P.ADV_DEBUG, P.LLM_DEBUG)),
    ABOUT("settings.aboutPanel.title", null, listOf(P.VERSION)),
}

/** The routes the page reads, as relative paths (the client's base may carry a path of its own). */
object P {
    const val BRANDING = "api/settings/branding"
    const val MUSIC_DIR = "api/settings/music_directory"
    const val JOB_PRIORITY = "api/settings/job_priority"
    const val PROFILE = "api/settings/profile"
    const val MODEL_LIST = "api/model/list?refresh=true"
    const val MODEL = "api/model"
    const val KEEP_READY = "api/settings/chat_keep_ready"
    const val RENDER_CHAT = "api/settings/chat_model_while_rendering"
    const val EMBED_LIST = "api/model/embedding/list"
    const val EMBED_PROMPTS = "api/model/embedding/prompts"
    const val RESOURCES = "api/model/resources"
    const val INDEX_INFO = "api/meta/index-info"
    const val RULES = "api/settings/rules_enabled"
    const val THINKING = "api/settings/chat_thinking_default"
    const val PLAN_MODE = "api/settings/plan_mode_default"
    const val WEB_ACCESS = "api/settings/web_access"
    const val CODE_NETWORK = "api/settings/model_code_network"
    const val RAG = "api/settings/rag-features"
    const val BEHAVIOR = "api/settings/behavior_learning"
    const val VERBATIM = "api/settings/verbatim_prompts"
    const val MEDIA_MODELS = "api/settings/media_models"
    const val IMAGE_KEEP = "api/settings/image_keep_loaded"
    const val IDENTITY = "api/cast-library/identity-check"
    const val IMAGE_STATUS = "api/batch-image/status"
    const val PROFILES = "api/settings/index_profiles"
    const val PAUSED = "api/index/paused"
    const val RERANKER = "api/meta/reranker"
    const val DOCLING = "api/meta/docling"
    const val AUTORESEARCH = "api/autoresearch/settings"
    const val CLAUDE = "api/claude/status"
    const val INBOUND = "api/settings/inbound_guard"
    const val MEMORY_COUNT = "api/memory?status=active&limit=1"
    const val CONFINE = "api/settings/confine_tool_paths"
    const val MCP = "api/automation/mcp/status"
    const val DISPLAY = "api/agent-control/display-status"
    const val IC_CONFIG = "api/interconnector/config"
    const val IC_PENDING = "api/interconnector/approvals/pending"
    const val IC_UPDATES = "api/interconnector/updates/check"
    const val AUTH = "api/auth/status"
    const val BACKUPS = "api/backups"
    const val BACKUP_SETTINGS = "api/backups/settings"
    const val INSTALL_COUNTER = "api/settings/install_counter"
    const val CHAT_COUNTS = "api/enhanced-chat/history/all"
    const val HISTORY = "api/meta/generation-history"
    const val ADV_DEBUG = "api/settings/advanced_debug"
    const val LLM_DEBUG = "api/settings/llm_debug"
    const val VERSION = "api/system/version"

    /** What the summary strip over the section list reads. */
    val STRIP = listOf(MODEL, EMBED_LIST, INDEX_INFO, RESOURCES, PROFILES, PAUSED, IMAGE_STATUS, IC_CONFIG, IC_PENDING, VERSION)
}

/** model_switch as the page follows it: loading, complete or error, with the machine's words. */
data class ModelSwitch(val status: String, val message: String?, val model: String?)

/** The restart after its confirmation: the request, then the machine coming back. */
enum class RestartPhase { STARTING, WAITING, BACK, FAILED }

data class MachineSettingsUi(
    val machine: SavedMachine? = null,
    val open: Section? = null,
    /** Each route's last answer, by path. */
    val res: Map<String, JsonObject> = emptyMap(),
    val failed: Map<String, GxError> = emptyMap(),
    val loading: Set<String> = emptySet(),
    /** Actions in flight, by an id the screen picks (a path, or a control's name). */
    val busy: Set<String> = emptySet(),
    val notice: Msg? = null,
    val refused: GxError.Refused? = null,
    val modelSwitch: ModelSwitch? = null,
    /** A key the machine just made; shown once, then forgotten. */
    val newKey: String? = null,
    val restart: RestartPhase? = null,
    val restartAttempt: Int = 0,
) {
    fun body(path: String): JsonObject? = res[path]
    fun data(path: String): JsonObject? = res[path]?.payload
    fun isBusy(id: String) = id in busy
}

/**
 * SettingsPage.jsx on the phone: each panel a screen of its own, reading only its routes when
 * it opens, with every switch, choice, action and confirmation the page has. What the page
 * keeps in the browser (theme, language, navigation, tips, the voice settings) is the app's own
 * and stays in App settings and the Voice tool.
 */
@HiltViewModel
class MachineSettingsViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
    private val secrets: SecretStore,
) : ViewModel() {
    private val _state = MutableStateFlow(MachineSettingsUi())
    val state: StateFlow<MachineSettingsUi> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private var live: Job? = null

    private suspend fun machine(): SavedMachine? = _state.value.machine
        ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { m -> _state.update { it.copy(machine = m) } }

    private suspend fun client(): GxClient? = machine()?.let { connections.client(it) }

    // --- reading ---------------------------------------------------------------------------

    suspend fun read(path: String): JsonObject? {
        val c = client() ?: return null
        _state.update { it.copy(loading = it.loading + path) }
        return try {
            val r = c.on(c.settings, "/$path") { get(path) }
            _state.update { it.copy(res = it.res + (path to r), failed = it.failed - path) }
            r
        } catch (e: GxError) {
            _state.update { it.copy(failed = it.failed + (path to e)) }
            null
        } finally {
            _state.update { it.copy(loading = it.loading - path) }
        }
    }

    private suspend fun readAll(paths: List<String>) = coroutineScope { paths.forEach { p -> launch { read(p) } } }

    fun reload(vararg paths: String) = viewModelScope.launch { readAll(paths.toList()) }

    /** Interconnector update check only on a client node, as the page asks. */
    private suspend fun readSync() {
        readAll(listOf(P.IC_CONFIG, P.IC_PENDING))
        val cfg = _state.value.data(P.IC_CONFIG)?.let { it["config"] as? JsonObject }
        if (cfg?.get("is_enabled")?.toString() == "true" && cfg["node_mode"]?.toString()?.trim('"') == "client") read(P.IC_UPDATES)
    }

    fun openSection(s: Section?) {
        _state.update { it.copy(open = s, refused = null) }
        setLive(true)
    }

    /** Pull to refresh: the open section's routes, or the strip on the list. */
    fun refresh() = pulls.pull {
        when (val s = _state.value.open) {
            null -> { readAll(P.STRIP); readSync() }
            Section.SYNC -> readSync()
            else -> readAll(s.reads)
        }
    }

    /**
     * While shown: the section's reads, the page's timers (keep-ready 10 s and resources 15 s on
     * Models, image status 30 s), and model_switch on the socket.
     */
    fun setLive(active: Boolean) {
        live?.cancel()
        if (!active) return
        live = viewModelScope.launch {
            val section = _state.value.open
            when (section) {
                null -> launch { readAll(P.STRIP); readSync() }
                Section.SYNC -> launch { readSync() }
                else -> launch { readAll(section.reads) }
            }
            if (section == Section.MODELS) {
                launch { while (isActive) { delay(10_000); read(P.KEEP_READY) } }
                launch { while (isActive) { delay(15_000); read(P.RESOURCES) } }
                launch { followModelSwitch() }
            }
            if (section == null || section == Section.GENERATION) launch { while (isActive) { delay(30_000); read(P.IMAGE_STATUS) } }
            if (section == Section.GENERATION) launch { pollWhileInstalling(P.IDENTITY, 1500) }
            if (section == Section.KNOWLEDGE) launch { pollWhileInstalling(P.RERANKER, 2000) }
            if (section == Section.KNOWLEDGE) launch { pollWhileInstalling(P.DOCLING, 2000) }
        }
    }

    private suspend fun pollWhileInstalling(path: String, ms: Long) {
        while (true) {
            delay(ms)
            val st = _state.value.body(path)?.let { it["install"] as? JsonObject }?.get("state")?.toString()?.trim('"')
            if (st == "running") read(path)
        }
    }

    private suspend fun followModelSwitch() {
        val m = machine() ?: return
        val socket = connections.socket(m)
        socket.connect()
        socket.on("model_switch").collect { arg ->
            val o = arg as? JSONObject ?: return@collect
            val status = o.optString("status")
            val sw = ModelSwitch(status, o.optString("message").takeIf { it.isNotEmpty() }, o.optString("model").takeIf { it.isNotEmpty() })
            _state.update { it.copy(modelSwitch = sw) }
            when (status) {
                // The page clears the line 2 s after a switch and 5 s after an error; the next event is not held up.
                "complete" -> viewModelScope.launch {
                    readAll(listOf(P.MODEL, P.RESOURCES, P.MODEL_LIST))
                    delay(2000)
                    _state.update { s -> if (s.modelSwitch == sw) s.copy(modelSwitch = null) else s }
                }
                "error" -> viewModelScope.launch {
                    delay(5000)
                    _state.update { s -> if (s.modelSwitch == sw) s.copy(modelSwitch = null) else s }
                }
            }
        }
    }

    // --- acting ----------------------------------------------------------------------------

    enum class Method { GET, POST, PUT, DELETE }

    /**
     * One write as the page makes it: [id] marks it busy, [ok] words the success from the answer
     * (null says nothing), [fail] words a failure, then [reload] reads those routes again. A
     * refusal also shows the key notice over the section.
     */
    fun act(
        id: String,
        method: Method,
        path: String,
        body: JsonObject = JsonObject(emptyMap()),
        reload: List<String> = emptyList(),
        fail: (GxError) -> Msg? = { Msg.raw(reason(it), error = true) },
        ok: (JsonObject) -> Msg? = { null },
        after: suspend (JsonObject) -> Unit = {},
    ) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = it.busy + id) }
        try {
            val r = c.on(c.settings, "/$path") {
                when (method) {
                    Method.GET -> get(path)
                    Method.POST -> post(path, body)
                    Method.PUT -> put(path, body)
                    Method.DELETE -> delete(path, body)
                }
            }
            ok(r)?.let { m -> _state.update { it.copy(notice = m) } }
            _state.update { it.copy(refused = null) }
            after(r)
        } catch (e: GxError) {
            _state.update { it.copy(notice = fail(e), refused = e as? GxError.Refused ?: it.refused) }
        } finally {
            _state.update { it.copy(busy = it.busy - id) }
            if (reload.isNotEmpty()) readAll(reload)
        }
    }

    /** Changes a stored answer at once, for the switches the page flips before the machine answers. */
    fun optimistic(path: String, change: (JsonObject) -> JsonObject) =
        _state.update { s -> s.res[path]?.let { s.copy(res = s.res + (path to change(it))) } ?: s }

    fun clearNotice() = _state.update { it.copy(notice = null) }
    fun clearRefused() = _state.update { it.copy(refused = null) }
    fun say(m: Msg) = _state.update { it.copy(notice = m) }

    // --- the few that are more than one call ------------------------------------------------

    /** POST /api/settings/branding as FormData: the logo picked on the phone and/or the nickname. */
    fun saveBranding(name: String?, logo: Uri?, okKey: String, failKey: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = it.busy + "branding") }
        try {
            val parts = buildList {
                if (logo != null) {
                    val bytes = withContext(Dispatchers.IO) { context.contentResolver.openInputStream(logo)?.use { it.readBytes() } } ?: error("cannot read the picture")
                    val mime = context.contentResolver.getType(logo) ?: "image/png"
                    val ext = mime.substringAfter('/').substringBefore(';').ifBlank { "png" }
                    add(MultipartBody.Part.createFormData("logo", "logo.$ext", bytes.toRequestBody(mime.toMediaTypeOrNull())))
                }
                name?.trim()?.takeIf { it.isNotEmpty() }?.let { add(MultipartBody.Part.createFormData("system_name", it)) }
            }
            if (parts.isEmpty()) return@launch
            c.on(c.settings, "/${P.BRANDING}") { postForm(P.BRANDING, parts) }
            _state.update { it.copy(notice = Msg.of(okKey)) }
        } catch (e: GxError) {
            _state.update { it.copy(notice = Msg.of(failKey, "error" to reason(e), error = true), refused = e as? GxError.Refused ?: it.refused) }
        } catch (t: Exception) {
            _state.update { it.copy(notice = Msg.of(failKey, "error" to (t.message ?: "?"), error = true)) }
        } finally {
            _state.update { it.copy(busy = it.busy - "branding") }
            read(P.BRANDING)
        }
    }

    /** handleStartOllama: start, and when the plugin is disabled, enable it and start again. */
    fun startOllama() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = it.busy + "ollama") }
        try {
            val r = try {
                c.on(c.plugins, "/api/plugins/ollama/start") { start("ollama") }
            } catch (e: GxError.Server) {
                if ((e.serverMessage ?: "").contains("disabled", ignoreCase = true)) {
                    c.on(c.plugins, "/api/plugins/ollama/enable") { enable("ollama") }
                    c.on(c.plugins, "/api/plugins/ollama/start") { start("ollama") }
                } else throw e
            }
            val d = r.data
            if (d?.gated == true) {
                _state.update { it.copy(notice = Msg.of("settings.models.ollamaCooldown", "seconds" to kotlin.math.ceil(d.cooldownRemaining ?: 0.0).toInt(), error = true)) }
            } else {
                _state.update { it.copy(notice = Msg.of("settings.models.ollamaRunning")) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(notice = Msg.of("settings.models.ollamaStartFailed", "error" to reason(e), error = true), refused = e as? GxError.Refused ?: it.refused) }
        } finally {
            _state.update { it.copy(busy = it.busy - "ollama") }
            readAll(listOf(P.MODEL_LIST, P.MODEL))
        }
    }

    /**
     * Rules export: GET /api/meta/rules/export saved to Download/Guaardvark under the page's file
     * name, then the count from the saved copy.
     */
    fun exportRules() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = it.busy + "exportRules", notice = Msg.of("settings.rules.exporting")) }
        try {
            val r = c.on(c.settings, "/api/meta/rules/export") { get("api/meta/rules/export") }
            val rules = r["rules"] as? kotlinx.serialization.json.JsonArray
            if (rules == null) { _state.update { it.copy(notice = Msg.of("settings.rules.invalidExport", error = true)) }; return@launch }
            val stamp = java.text.SimpleDateFormat("yyyy-MM-dd'T'HH-mm-ss", java.util.Locale.ROOT).format(java.util.Date())
            saveToPhone(context, c, "api/meta/rules/export", "guaardvark_rules_export_$stamp.json", "file", null)
            _state.update { it.copy(notice = Msg.of("settings.rules.exported", "count" to rules.size)) }
        } catch (e: GxError) {
            _state.update { it.copy(notice = Msg.of("settings.rules.exportFailed", "error" to reason(e), error = true), refused = e as? GxError.Refused ?: it.refused) }
        } catch (t: Exception) {
            _state.update { it.copy(notice = Msg.of("settings.rules.exportFailed", "error" to (t.message ?: "?"), error = true)) }
        } finally {
            _state.update { it.copy(busy = it.busy - "exportRules") }
        }
    }

    /** handleImportRulesClick: the picked file must hold a rules array; the summary as the page builds it. */
    fun importRules(uri: Uri, name: String) = viewModelScope.launch {
        _state.update { it.copy(notice = Msg.of("settings.rules.importing", "name" to name)) }
        val rules = try {
            val text = withContext(Dispatchers.IO) { context.contentResolver.openInputStream(uri)?.use { it.readBytes().decodeToString() } } ?: ""
            GxJson.parseToJsonElement(text).jsonObject["rules"] as? kotlinx.serialization.json.JsonArray
        } catch (t: Exception) {
            null
        }
        if (rules == null) { say(Msg.of("settings.rules.invalidJson", error = true)); return@launch }
        act("importRules", Method.POST, "api/meta/rules/import", JsonObject(mapOf("rules" to rules)),
            fail = { Msg.of("settings.rules.importFailed", "error" to reason(it), error = true) },
            ok = { r -> Msg(key = RULES_SUMMARY, args = mapOf("r" to r), error = r.arr("errors").isNotEmpty()) },
        )
    }

    /**
     * After a key change on the machine: the phone keeps the new key for this machine (the web UI
     * signs its browser in with it), and shows it once.
     */
    fun keyChanged(newKey: String?) = viewModelScope.launch {
        val m = machine() ?: return@launch
        if (newKey != null) secrets.setApiKey(m.id, newKey) else secrets.removeApiKey(m.id)
        connections.forget(m.id)
        _state.update { it.copy(newKey = newKey, refused = null) }
        read(P.AUTH)
    }

    fun dismissNewKey() = _state.update { it.copy(newKey = null) }

    /** Download a backup to the phone's Download/Guaardvark. */
    fun downloadBackup(name: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = it.busy + "dl:$name") }
        try {
            saveToPhone(context, c, "api/backups/" + Uri.encode(name) + "/download", name, "file", null)
            _state.update { it.copy(notice = Msg(key = SAVED_KEY, args = mapOf("name" to name))) }
        } catch (e: GxError) {
            _state.update { it.copy(notice = Msg.of("messages.backups.downloadFailed", "status" to reason(e), error = true), refused = e as? GxError.Refused ?: it.refused) }
        } catch (t: Exception) {
            _state.update { it.copy(notice = Msg.raw(t.message ?: "?", error = true)) }
        } finally {
            _state.update { it.copy(busy = it.busy - "dl:$name") }
        }
    }

    /**
     * The restart after its confirmation (RebootProgressModal without its log server, which a
     * phone cannot reach): POST /api/reboot, then /api/health every 3 s, up to 60 times.
     */
    fun restart() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(restart = RestartPhase.STARTING, restartAttempt = 0) }
        try {
            val r = withContext(Dispatchers.IO) { c.dashboard.restartServices().also { resp -> runCatching { resp.body()?.close() } } }
            if (!r.isSuccessful) {
                val body = withContext(Dispatchers.IO) { r.errorBody()?.string() }
                throw com.guaardvark.mobile.net.RefusalParser.parse(r.code(), body, "/api/reboot")
            }
        } catch (e: GxError) {
            // The connection dropping as the services go down is expected; a refusal is not.
            if (e is GxError.Refused || e is GxError.Server) {
                _state.update { it.copy(restart = RestartPhase.FAILED, notice = Msg.of("backups.reboot.startFailed", "error" to reason(e), error = true), refused = e as? GxError.Refused ?: it.refused) }
                return@launch
            }
        } catch (t: Throwable) {
            if (t is kotlinx.coroutines.CancellationException) throw t
        }
        _state.update { it.copy(restart = RestartPhase.WAITING) }
        delay(3000)
        for (attempt in 1..60) {
            _state.update { it.copy(restartAttempt = attempt) }
            val up = runCatching { c.on(c.settings, "/api/health") { get("api/health") } }.getOrNull()
            if (up?.str("status") == "ok") {
                _state.update { it.copy(restart = RestartPhase.BACK) }
                connections.forget(machine()?.id ?: return@launch)
                refresh()
                return@launch
            }
            delay(3000)
        }
        _state.update { it.copy(restart = RestartPhase.FAILED, notice = Msg.of("backups.reboot.didNotComeBack", error = true)) }
    }

    fun dismissRestart() = _state.update { it.copy(restart = null) }

    companion object {
        /** A Msg key the screen words itself: the rules import summary from the answer in args["r"]. */
        const val RULES_SUMMARY = "app.rulesSummary"
        const val SAVED_KEY = "app.saved"

        fun reason(e: GxError): String = when (e) {
            is GxError.Server -> e.serverMessage ?: "HTTP ${e.status}"
            is GxError.Refused -> e.serverMessage
            is GxError.NotFound -> "Not found: ${e.path}"
            else -> e::class.simpleName ?: "?"
        }
    }
}
