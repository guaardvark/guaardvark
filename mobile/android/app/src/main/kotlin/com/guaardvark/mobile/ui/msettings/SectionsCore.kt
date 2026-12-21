package com.guaardvark.mobile.ui.msettings

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.sj.bool
import com.guaardvark.mobile.net.sj.int
import com.guaardvark.mobile.net.sj.long
import com.guaardvark.mobile.net.sj.num
import com.guaardvark.mobile.net.sj.obj
import com.guaardvark.mobile.net.sj.objs
import com.guaardvark.mobile.net.sj.payload
import com.guaardvark.mobile.net.sj.str
import com.guaardvark.mobile.ui.common.ConfirmActionDialog
import com.guaardvark.mobile.ui.library.Msg
import com.guaardvark.mobile.ui.msettings.MachineSettingsViewModel.Companion.reason
import com.guaardvark.mobile.ui.msettings.MachineSettingsViewModel.Method
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** The job order steps this version has words for (backend settings_utils.JOB_ORDER_MODES). */
private val JOB_ORDER_MODES = listOf("fifo", "balanced", "interactive")

/** A body with one field, as most settings writes are. */
fun body(key: String, value: Any?): JsonObject = buildJsonObject {
    when (value) {
        is Boolean -> put(key, value)
        is Number -> put(key, value)
        null -> put(key, kotlinx.serialization.json.JsonNull)
        else -> put(key, value.toString())
    }
}

/** A stored answer with one field of its payload changed, for the switches the page flips at once. */
fun JsonObject.withData(key: String, value: Any?): JsonObject {
    val inner = this.payload
    val changed = JsonObject(inner + (key to (if (value is Boolean) JsonPrimitive(value) else if (value is Number) JsonPrimitive(value) else JsonPrimitive(value?.toString()))))
    return if (this["data"] is JsonObject) JsonObject(this + ("data" to changed)) else changed
}

/** The page's persistToggle: flip at once, save, put it back and say so when the machine refuses. */
fun MachineSettingsViewModel.flip(path: String, field: String, next: Boolean, on: Msg?, off: Msg?, failed: (String) -> Msg, bodyField: String = field) {
    // One save at a time per switch, so a failure puts back the value from before it.
    if (state.value.isBusy(path)) return
    val before = state.value.data(path)?.bool(field)
    optimistic(path) { it.withData(field, next) }
    act(path, Method.POST, path, body(bodyField, next), fail = { e ->
        optimistic(path) { it.withData(field, before) }
        failed(reason(e))
    }, ok = { r -> r.str("error")?.let { e -> optimistic(path) { it.withData(field, before) }; failed(e) } ?: if (next) on else off })
}

// --- General -----------------------------------------------------------------------------------

@Composable
fun GeneralSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        val branding = state.data(P.BRANDING)
        var name by rememberSaveable(branding?.str("system_name")) { mutableStateOf(branding?.str("system_name").orEmpty()) }
        val pickLogo = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
            uri?.let { vm.saveBranding(name, it, "settings.generalPanel.imageUpdated", "settings.generalPanel.imageFailed") }
        }
        Cluster(tr("settings.generalPanel.nickname")) {
            OutlinedTextField(
                name, { name = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(tr("settings.generalPanel.nickname")) },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            )
            Actions {
                Act(tr("settings.generalPanel.save"), {
                    vm.saveBranding(name, null, "settings.general.nicknameSaved", "settings.general.nicknameFailed")
                }, enabled = name.trim().isNotEmpty() && name.trim() != branding?.str("system_name"), busy = state.isBusy("branding"), primary = true)
                Act(tr("settings.generalPanel.changeImage"), { pickLogo.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }, busy = state.isBusy("branding"))
            }
        }
        Cluster(tr("settings.generalPanel.theme"), stringResource(R.string.settings_browser_only)) {
            LinkRow(stringResource(R.string.settings_open_app_settings), nav.openAppSettings)
        }
        state.data(P.JOB_PRIORITY)?.let { jp ->
            Cluster(tr("settingsSections.jobOrder.label")) {
                // A machine from before the three steps answers only the switch: on is interactive first, off is first come, first served.
                val mode = jp.str("job_order_mode") ?: if (jp.bool("job_priority_enabled") == true) "interactive" else "fifo"
                val offered = (jp["modes"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content }?.filter { it in JOB_ORDER_MODES }
                val modes = offered?.takeIf { it.isNotEmpty() } ?: listOf("fifo", "interactive")
                Choices(mode, modes.map { it to tr("settingsSections.jobOrder.mode.$it") }, { v ->
                    vm.optimistic(P.JOB_PRIORITY) { it.withData("job_order_mode", v).withData("job_priority_enabled", v != "fifo") }
                    vm.act(P.JOB_PRIORITY, Method.POST, P.JOB_PRIORITY, buildJsonObject { put("job_order_mode", v); put("job_priority_enabled", v != "fifo") }, reload = listOf(P.JOB_PRIORITY),
                        fail = { Msg.of("settingsSections.jobOrder.notSaved", error = true) },
                        ok = { Msg.of("settingsSections.jobOrder.saved.$v") })
                }, enabled = !state.isBusy(P.JOB_PRIORITY))
                if (mode in JOB_ORDER_MODES) Hint(tr("settingsSections.jobOrder.explain.$mode"))
            }
        }
        state.data(P.MUSIC_DIR)?.let { md ->
            val saved = md.str("music_directory").orEmpty()
            var dir by rememberSaveable(saved) { mutableStateOf(saved) }
            Cluster(tr("settings.generalPanel.mediaLibrary"), tr("settings.generalPanel.mediaLibraryHelp")) {
                OutlinedTextField(dir, { dir = it }, Modifier.fillMaxWidth(), singleLine = true, placeholder = { Text("~/Music") })
                Act(tr("settings.generalPanel.save"), {
                    vm.act("music", Method.POST, P.MUSIC_DIR, body("music_directory", dir.trim()), reload = listOf(P.MUSIC_DIR),
                        fail = { Msg.of("settings.general.mediaPathFailed", "error" to reason(it), error = true) },
                        ok = { r -> r.str("error")?.let { Msg.of("settings.general.mediaPathFailed", "error" to it, error = true) } ?: Msg(key = "settings.general.mediaPathSaved", args = mapOf("path" to dir.trim().ifEmpty { null })) },
                    )
                }, enabled = dir.trim() != saved, busy = state.isBusy("music"), primary = dir.trim() != saved)
            }
        }
        state.data(P.PROFILE)?.let { ProfileCluster(it, state, vm) }
    }
}

@Composable
private fun ProfileCluster(p: JsonObject, state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    val available = p.objs("available")
    val configured = p.str("configured")
    val active = p.obj("active")
    // As ProfileSection: a stock install never needs it.
    val show = available.any { it.str("source") == "extension" } || (configured ?: "workstation") != "workstation" || (active?.str("name") ?: "workstation") != "workstation"
    if (!show) return
    val writable = p.bool("env_writable") != false
    var chosen by rememberSaveable(configured) { mutableStateOf(configured ?: active?.str("name")) }
    val desc = available.firstOrNull { it.str("name") == chosen }?.str("description")
    Cluster(tr("settingsSections.profile.label"), listOfNotNull(desc, tr("settingsSections.profile.help")).joinToString(" "), note = if (writable) tr("settingsSections.profile.noteRestart") else tr("settingsSections.profile.noteLocked")) {
        SelectRow(
            tr("settingsSections.profile.profile"), chosen,
            available.map { (it.str("name") ?: "") to ((it.str("label") ?: it.str("name") ?: "") + if (it.str("source") == "extension") tr("settingsSections.profile.extension") else "") },
            { chosen = it }, enabled = writable && !state.isBusy("profile"),
        )
        Act(tr("settingsSections.profile.apply"), {
            val label = available.firstOrNull { it.str("name") == chosen }?.str("label") ?: chosen
            vm.act("profile", Method.POST, P.PROFILE, body("name", chosen), reload = listOf(P.PROFILE),
                fail = { Msg.of("settingsSections.profile.setFailed", "error" to reason(it), error = true) },
                ok = { Msg.of("settingsSections.profile.setTo", "profile" to label) })
        }, enabled = writable && chosen != configured, busy = state.isBusy("profile"), primary = chosen != configured)
        if (!writable) Hint(tr("settingsSections.profile.locked"))
        active?.str("fallback_reason")?.let { Hint(it, MaterialTheme.colorScheme.tertiary) }
        if (configured != null && active?.str("name") != null && configured != active.str("name")) {
            Hint(tr("settingsSections.profile.restartNeeded", "name" to (active.str("label") ?: active.str("name"))), MaterialTheme.colorScheme.tertiary)
        }
    }
}

// --- Models ------------------------------------------------------------------------------------

private fun sizeClass(m: JsonObject): String? {
    val n = m.obj("details")?.str("parameter_size")?.takeWhile { it.isDigit() || it == '.' }?.toDoubleOrNull() ?: return null
    return when { n <= 3 -> "small"; n <= 10 -> "medium"; else -> "large" }
}

private val SIZE_LABELS = mapOf("small" to "≤3B", "medium" to "3–10B", "large" to ">10B")

@Composable
private fun bytesShort(b: Long?): String? = b?.let { sizeText(it) }

@Composable
fun ModelsSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        val list = state.data(P.MODEL_LIST)
        val models = list?.objs("models").orEmpty()
        val offline = list?.bool("ollama_offline") == true
        val active = state.data(P.MODEL)?.str("model")?.takeIf { it.isNotBlank() && it != "N/A" }
        var selected by rememberSaveable(active) { mutableStateOf(active) }
        var sizeFilter by rememberSaveable { mutableStateOf<String?>(null) }
        val switching = state.modelSwitch?.status == "loading" || state.isBusy("setModel")
        Cluster(tr("settings.modelsPanel.chat"), tr("settings.modelsPanel.chatHelp")) {
            val sizes = listOf("small", "medium", "large").filter { s -> models.any { sizeClass(it) == s } }
            if (sizes.size > 1) {
                Choices(sizeFilter ?: "all", listOf("all" to tr("settings.modelsPanel.all")) + sizes.map { s -> s to "${SIZE_LABELS[s]} · ${models.count { sizeClass(it) == s }}" }, { sizeFilter = it.takeIf { v -> v != "all" } })
            }
            val shown = models.filter { sizeFilter == null || sizeClass(it) == sizeFilter || it.str("name") == active }
            val withActive = if (active != null && shown.none { it.str("name") == active }) listOf(buildJsonObject { put("name", active) }) + shown else shown
            SelectRow(
                tr("settings.modelsPanel.chatModel"), selected,
                withActive.map { m ->
                    val n = m.str("name").orEmpty()
                    val extra = listOfNotNull(m.obj("details")?.str("parameter_size"), bytesShort(m.long("size")))
                    n to (n + if (extra.isEmpty()) "" else " (" + extra.joinToString(", ") + ")")
                },
                { selected = it }, enabled = !switching, error = models.isNotEmpty() && models.none { it.str("name") == selected }, tag = "chatModel",
            )
            Actions {
                Act(tr("settings.modelsPanel.setActive"), {
                    val m = selected ?: run { vm.say(Msg.of("settings.models.selectFirst", error = true)); return@Act }
                    vm.act("setModel", Method.POST, "api/model/set", body("model", m),
                        fail = { Msg.raw(reason(it).ifBlank { "?" }, error = true) },
                        ok = { Msg.of("settings.models.switching", "model" to m) })
                }, enabled = selected != active && !switching && !offline, busy = switching, primary = selected != active, tag = "setModel")
                Act(tr("settings.modelsPanel.test"), {
                    vm.act("testLlm", Method.POST, "api/meta/test-llm",
                        fail = { Msg.of("settings.modelsPanel.testFailed", "error" to reason(it), error = true) },
                        ok = { r -> Msg.of("settings.modelsPanel.answered", "model" to (active ?: "?"), "seconds" to (r.payload.num("duration_sec") ?: r.num("duration_sec") ?: "?")) })
                }, enabled = !switching, busy = state.isBusy("testLlm"))
                TextButton(onClick = { vm.reload(P.MODEL_LIST, P.MODEL) }) { Text(tr("settings.modelsPanel.refreshAria")) }
            }
            LinkRow(tr("settings.modelsPanel.manage"), { nav.openWeb("/settings#settings-models") }, web = true)
            state.modelSwitch?.takeIf { it.status == "loading" }?.let { sw ->
                LinearProgressIndicator(Modifier.fillMaxWidth())
                Hint(sw.message ?: tr("settings.modelsPanel.switching"))
            }
            state.modelSwitch?.takeIf { it.status != "loading" }?.let { sw ->
                Hint(sw.message ?: if (sw.status == "complete") tr("settings.models.switchedSuccess", "model" to (sw.model ?: "")) else tr("settings.models.switchFailed"),
                    if (sw.status == "error") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
            }
            if (offline) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill(tr("settings.modelsPanel.ollamaOff"), Tone.WARN, Modifier.weight(1f))
                    Act(tr("settings.modelsPanel.startOllama"), { vm.startOllama() }, busy = state.isBusy("ollama"), primary = true)
                }
                Hint(tr("settings.modelsPanel.ollamaOffTooltip"))
            }
            state.data(P.KEEP_READY)?.let { kr ->
                val on = kr.bool("enabled") == true
                ToggleRow(tr("settings.modelsPanel.keepReady"), on, { next ->
                    vm.act(P.KEEP_READY, Method.POST, P.KEEP_READY, body("enabled", next), reload = listOf(P.KEEP_READY),
                        fail = { Msg.of("settings.models.keepReadyFailed", "error" to reason(it), error = true) })
                }, help = tr("settings.modelsPanel.keepReadyTooltip"), enabled = !state.isBusy(P.KEEP_READY) && kr.bool("env_writable") != false)
                if (on) {
                    val st = kr.str("state")
                    Pill(
                        when (st) { "ready" -> tr("settings.modelsPanel.keepReadyLoaded"); "loading" -> tr("settings.modelsPanel.keepReadyLoading"); "stepped aside" -> tr("settings.modelsPanel.keepReadySteppedAside"); else -> tr("settings.modelsPanel.keepReadyWaiting") },
                        when (st) { "ready" -> Tone.OK; "loading" -> Tone.INFO; else -> Tone.WARN },
                    )
                    kr.str("detail")?.takeIf { st != "ready" }?.let { Hint(it) }
                }
            }
            state.data(P.RENDER_CHAT)?.takeIf { it["models"] is kotlinx.serialization.json.JsonArray }?.let { rc ->
                val choices = rc.objs("models")
                val choice = rc.str("choice")?.takeIf { c -> c == "auto" || c == "same" || choices.any { it.str("name") == c } } ?: "auto"
                val autoLabel = rc.str("automatic")?.let { tr("settings.modelsPanel.renderTimeAuto", "model" to it) }
                    ?: if (rc.bool("ollama_online") == false) tr("settings.modelsPanel.renderTimeAutoOffline") else tr("settings.modelsPanel.renderTimeAutoNone")
                SelectRow(
                    tr("settings.modelsPanel.renderTimeModel"), choice,
                    listOf("auto" to autoLabel, "same" to tr("settings.modelsPanel.renderTimeSame")) + choices.map { m ->
                        val n = m.str("name").orEmpty()
                        val extra = listOfNotNull(m.str("parameter_size"), bytesShort(m.long("size")))
                        n to (n + if (extra.isEmpty()) "" else " (" + extra.joinToString(", ") + ")")
                    },
                    { v -> vm.act(P.RENDER_CHAT, Method.POST, P.RENDER_CHAT, body("choice", v), reload = listOf(P.RENDER_CHAT), fail = { Msg.of("settings.models.renderTimeFailed", "error" to reason(it), error = true) }) },
                    enabled = !state.isBusy(P.RENDER_CHAT),
                )
                Hint(tr("settings.modelsPanel.renderTimeHelp"))
            }
        }
        EmbeddingCluster(state, vm)
    }
}

@Composable
private fun EmbeddingCluster(state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    val el = state.body(P.EMBED_LIST)?.takeIf { it.bool("success") == true }?.obj("data") ?: return
    val models = el.objs("models")
    val current = el.str("active")
    var selected by rememberSaveable(current) { mutableStateOf(current) }
    var dimFilter by rememberSaveable { mutableStateOf<Int?>(null) }
    var confirmSwitch by remember { mutableStateOf(false) }
    var confirmReindex by remember { mutableStateOf(false) }
    val switching = state.isBusy("embedSet")
    Cluster(tr("settings.modelsPanel.embedding"), tr("settings.modelsPanel.embeddingHelp")) {
        val dims = models.mapNotNull { it.int("dimensions") }.distinct().sorted()
        if (dims.size > 1) {
            Choices((dimFilter ?: "all").toString(), listOf("all" to tr("settings.modelsPanel.all")) + dims.map { d -> d.toString() to "${d}d · ${models.count { it.int("dimensions") == d }}" }, { dimFilter = it.toIntOrNull() })
        }
        SelectRow(
            tr("settings.modelsPanel.embeddingModel"), selected,
            models.filter { dimFilter == null || it.int("dimensions") == dimFilter || it.str("name") == current }.map { m ->
                val n = m.str("name").orEmpty()
                val extra = listOfNotNull(m.int("size_mb")?.let { "${it}MB" }, m.int("dimensions")?.let { "${it}d" })
                n to (n + if (extra.isEmpty()) "" else " (" + extra.joinToString(", ") + ")")
            },
            { selected = it }, enabled = !switching,
        )
        Actions {
            Act(tr("settings.modelsPanel.setActive"), { confirmSwitch = true }, enabled = selected != current, busy = switching, primary = selected != current)
            TextButton(onClick = { vm.reload(P.EMBED_LIST, P.EMBED_PROMPTS) }) { Text(tr("settings.modelsPanel.embeddingRefreshAria")) }
        }
        state.data(P.EMBED_PROMPTS)?.takeIf { it.bool("reindex_suggested") == true }?.let { pr ->
            Hint(tr("settings.modelsPanel.reindexHint", "model" to pr.str("model")))
            Act(tr("settings.modelsPanel.reindex"), { confirmReindex = true }, enabled = !switching, busy = state.isBusy("reindex"), primary = true)
        }
    }
    if (confirmSwitch) {
        ConfirmActionDialog(
            title = tr("settings.dialogs.embeddingTitle"), description = tr("settings.dialogs.embeddingDescription"),
            confirmLabel = tr("settings.dialogs.embeddingConfirm"),
            facts = listOf(tr("settings.dialogs.newModel") to (selected ?: "—")),
            keeps = tr("settings.dialogs.embeddingKeeps"),
            onDismiss = { confirmSwitch = false },
            onConfirm = {
                confirmSwitch = false
                val m = selected ?: return@ConfirmActionDialog
                vm.act("embedSet", Method.POST, "api/model/embedding/set", body("model", m),
                    reload = listOf(P.EMBED_LIST, P.EMBED_PROMPTS, P.RESOURCES, P.PROFILES),
                    fail = { Msg.of("settings.embedding.notSwitched", "error" to reason(it), error = true) },
                    ok = { r -> embeddingMessage(r, m) })
            },
        )
    }
    if (confirmReindex) {
        val pr = state.data(P.EMBED_PROMPTS)
        ConfirmActionDialog(
            title = tr("settings.dialogs.reindexTitle"), description = tr("settings.dialogs.reindexDescription", "model" to (pr?.str("model") ?: "")),
            confirmLabel = tr("settings.dialogs.reindexConfirm"),
            facts = listOf(tr("settings.dialogs.documentPrompt") to (pr?.obj("new_index")?.str("document") ?: "—")),
            keeps = tr("settings.dialogs.reindexKeeps"), reversible = true,
            onDismiss = { confirmReindex = false },
            onConfirm = {
                confirmReindex = false
                vm.act("reindex", Method.POST, "api/model/embedding/reindex", reload = listOf(P.EMBED_PROMPTS),
                    fail = { Msg.of("settings.embedding.reindexFailed", "error" to reason(it), error = true) },
                    ok = { r -> reindexMessage(r) })
            },
        )
    }
}

/** The "not rebuilt" note the page appends: each kind of row a switch could not rebuild. */
private fun notRebuilt(p: JsonObject): Msg? {
    val items = p.objs("not_rebuilt")
    if (items.isEmpty()) return null
    return Msg("settings.embedding.notRebuilt", mapOf("items" to items.map { Msg.of("settings.embedding.notRebuiltItem", "rows" to (it.int("rows") ?: 0), "kind" to (it.str("kind") ?: "").replace('_', ' '), "how" to (it.str("how") ?: "")) }))
}

private fun embeddingMessage(r: JsonObject, model: String): Msg {
    if (r.bool("success") == false) return Msg(key = "settings.embedding.switchFailed", raw = r.obj("error")?.str("message"), error = true)
    val p = r.payload
    if (p.bool("index_cleared") != true) return Msg.of("settings.embedding.already", "model" to model)
    val pending = p.int("reindex_pending") ?: 0
    val main = if (pending > 0) Msg.of("settings.embedding.switchedPending", "model" to model, "dims" to p.int("dimensions"), "queued" to (p.int("reindex_queued") ?: 0), "pending" to pending)
    else Msg.of("settings.embedding.switched", "model" to model, "dims" to p.int("dimensions"), "queued" to (p.int("reindex_queued") ?: 0))
    val note = notRebuilt(p)
    return Msg(key = JOINED, args = mapOf("parts" to listOfNotNull(main, note)), error = false)
}

private fun reindexMessage(r: JsonObject): Msg {
    val p = r.payload
    val pending = p.int("reindex_pending") ?: 0
    val main = if (pending > 0) Msg.of("settings.embedding.reindexStartedPending", "model" to p.str("model"), "queued" to (p.int("reindex_queued") ?: 0), "pending" to pending)
    else Msg.of("settings.embedding.reindexStarted", "model" to p.str("model"), "queued" to (p.int("reindex_queued") ?: 0))
    return Msg(key = JOINED, args = mapOf("parts" to listOfNotNull(main, notRebuilt(p))))
}

/** A Msg the screen words by joining the messages in args["parts"] with a space. */
const val JOINED = "app.joined"

// --- Chat --------------------------------------------------------------------------------------

@Composable
fun ChatSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Cluster(tr("settings.chatPanel.capabilities"), tr("settings.chatPanel.capabilitiesHelp")) {
            state.data(P.RULES)?.let { d ->
                ToggleRow(tr("settings.chatPanel.rules"), d.bool("rules_enabled") == true, { n ->
                    vm.flip(P.RULES, "rules_enabled", n, Msg.of("settings.rules.enabled"), Msg.of("settings.rules.disabled"), { Msg.of("settings.rules.toggleFailed", error = true) })
                }, help = tr("settings.chatPanel.rulesTooltip"), onSettings = { nav.openWeb("/rules") })
            }
            state.data(P.THINKING)?.let { d ->
                ToggleRow(tr("settings.chatPanel.thinking"), d.bool("chat_thinking_default") == true, { n ->
                    vm.flip(P.THINKING, "chat_thinking_default", n, Msg.of("settings.chat.thinkingOn"), Msg.of("settings.chat.thinkingOff"), { Msg.of("settings.chat.thinkingFailed", error = true) })
                }, help = tr("settings.chatPanel.thinkingTooltip"))
            }
            state.data(P.PLAN_MODE)?.let { d ->
                ToggleRow(tr("settings.chatPanel.planMode"), d.bool("plan_mode_default") == true, { n ->
                    vm.flip(P.PLAN_MODE, "plan_mode_default", n, Msg.of("settings.chat.planModeOn"), Msg.of("settings.chat.planModeOff"), { Msg.of("settings.chat.planModeFailed", error = true) })
                }, help = tr("settings.chatPanel.planModeTooltip"))
            }
            val web = state.data(P.WEB_ACCESS)?.bool("allow_web_search") == true
            state.data(P.WEB_ACCESS)?.let {
                ToggleRow(tr("settings.chatPanel.webAccess"), web, { n ->
                    vm.flip(P.WEB_ACCESS, "allow_web_search", n, Msg.of("settings.web.enabled"), Msg.of("settings.web.disabled"), { e -> Msg.of("settings.web.saveFailedWithError", "error" to e, error = true) })
                    // The machine clears model code network with web access; show it so at once.
                    if (!n) vm.optimistic(P.CODE_NETWORK) { it.withData("model_code_network", false) }
                }, help = tr("settings.chatPanel.webAccessTooltip"))
            }
            state.data(P.CODE_NETWORK)?.let { d ->
                ToggleRow(tr("settings.chatPanel.modelCodeNetwork"), web && d.bool("model_code_network") == true, { n ->
                    vm.flip(P.CODE_NETWORK, "model_code_network", n, Msg.of("settings.chat.modelCodeNetworkOn"), Msg.of("settings.chat.modelCodeNetworkOff"), { e -> Msg(key = "settings.chat.modelCodeNetworkFailed", raw = e.takeIf { it.isNotBlank() }, error = true) })
                }, help = if (web) tr("settings.chatPanel.modelCodeNetworkTooltip") else tr("settings.chatPanel.modelCodeNetworkNeedsWeb"), enabled = web)
            }
            Divider()
            Text(tr("settings.chatPanel.voiceChat"), style = MaterialTheme.typography.bodyLarge)
            Hint(stringResource(R.string.settings_voice_on_phone))
            LinkRow(tr("navigation.items.voice-mic"), nav.openVoice)
        }
        Cluster(tr("settings.chatPanel.retrieval"), tr("settings.chatPanel.retrievalHelp")) {
            state.data(P.RAG)?.let { d ->
                ToggleRow(tr("settings.chatPanel.enhancedContext"), d.bool("enhanced_context") == true, { n ->
                    vm.act("ragEnhanced", Method.PUT, P.RAG, body("enhanced_context", n), reload = listOf(P.RAG),
                        fail = { Msg.of(if (n) "settings.rag.enhancedEnableFailed" else "settings.rag.enhancedDisableFailed", "error" to reason(it), error = true) },
                        ok = { Msg.of(if (n) "settings.rag.enhancedOn" else "settings.rag.enhancedOff") })
                }, help = tr("settings.chatPanel.enhancedContextTooltip"), enabled = !state.isBusy("ragEnhanced"))
                ToggleRow(tr("settings.chatPanel.advancedRag"), d.bool("advanced_rag") == true, { n ->
                    vm.act("ragAdvanced", Method.PUT, P.RAG, body("advanced_rag", n), reload = listOf(P.RAG),
                        fail = { Msg.of(if (n) "settings.rag.advancedEnableFailed" else "settings.rag.advancedDisableFailed", "error" to reason(it), error = true) },
                        ok = { Msg.of(if (n) "settings.rag.advancedOn" else "settings.rag.advancedOff") })
                }, help = tr("settings.chatPanel.advancedRagTooltip"), enabled = !state.isBusy("ragAdvanced"))
            }
            state.data(P.BEHAVIOR)?.let { d ->
                ToggleRow(tr("settings.chatPanel.behaviourLearning"), d.bool("behavior_learning_enabled") == true, { n ->
                    vm.flip(P.BEHAVIOR, "behavior_learning_enabled", n, Msg.of("settings.toggles.behaviourOn"), Msg.of("settings.toggles.behaviourOff"), { e -> Msg.of("settings.toggles.saveFailed", "error" to e, error = true) })
                }, help = tr("settings.chatPanel.behaviourLearningTooltip"))
            }
        }
    }
}

// --- Generation --------------------------------------------------------------------------------

@Composable
fun GenerationSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        state.data(P.VERBATIM)?.let { v ->
            val forced = v.bool("forced_by_env") == true
            Cluster(tr("settings.generationPanel.prompts"), tr("settings.generationPanel.promptsHelp")) {
                ToggleRow(tr("settings.generationPanel.verbatim"), v.bool("enabled") == true, { n ->
                    vm.act(P.VERBATIM, Method.POST, P.VERBATIM, body("enabled", n), reload = listOf(P.VERBATIM),
                        fail = { Msg.of("settings.toggles.verbatimFailed", "error" to reason(it), error = true) },
                        ok = { r -> if (r.payload.bool("enabled") == null) Msg.of("settings.toggles.verbatimNotConfirmed", error = true) else Msg.of(if (n) "settings.toggles.verbatimOn" else "settings.toggles.verbatimOff") })
                }, help = if (forced) tr("settings.generationPanel.verbatimForcedTooltip") else tr("settings.generationPanel.verbatimTooltip"),
                    enabled = !forced && !state.isBusy(P.VERBATIM), note = if (forced) tr("settings.generationPanel.forcedByEnv") else null)
            }
        }
        state.data(P.MEDIA_MODELS)?.takeIf { it["error"] == null }?.let { mm -> MediaModelsClusters(mm, state, vm) }
        state.data(P.IMAGE_KEEP)?.let { ik ->
            val minutes = ik.int("minutes") ?: 0
            Cluster(tr("settings.generationPanel.betweenBatches"), tr("settings.generationPanel.betweenBatchesHelp")) {
                val opts = listOf("0" to tr("settings.generationPanel.unload")) + listOf(10, 30, 60).map { m ->
                    m.toString() to if (m == 60) tr("settings.generationPanel.keepHour") else tr("settings.generationPanel.keepMinutes", "minutes" to m)
                } + if (minutes !in listOf(0, 10, 30, 60)) listOf(minutes.toString() to tr("settings.generationPanel.keepMinutes", "minutes" to minutes)) else emptyList()
                Choices(minutes.toString(), opts, { v ->
                    val m = v.toInt()
                    vm.act(P.IMAGE_KEEP, Method.POST, P.IMAGE_KEEP, body("minutes", m), reload = listOf(P.IMAGE_KEEP),
                        fail = { Msg.of("settings.generation.saveFailed", "error" to reason(it), error = true) },
                        ok = { r -> if (r.payload.num("minutes") == null) Msg.of("settings.generation.keepNotConfirmed", error = true) else if (m == 0) Msg.of("settings.generation.unloadEachBatch") else Msg.of("settings.generation.keepMinutes", "minutes" to m) })
                }, enabled = !state.isBusy(P.IMAGE_KEEP))
            }
        }
        state.body(P.IDENTITY)?.let { IdentityCheck(it, state, vm) }
        Cluster(tr("settings.generationPanel.libraries"), tr("settings.generationPanel.librariesHelp")) {
            val img = state.body(P.IMAGE_STATUS)
            val d = img?.takeIf { it.bool("success") == true }?.obj("data")
            val available = d?.bool("service_available") == true && d.bool("image_generator_available") == true
            Pill(
                when { img == null -> tr("settings.generationPanel.imageChecking"); available -> tr("settings.generationPanel.imageAvailable"); else -> tr("settings.generationPanel.imageUnavailable") },
                when { img == null -> Tone.WARN; available -> Tone.OK; else -> Tone.NEUTRAL },
            )
            if (img != null && !available) Hint(d?.str("error") ?: tr("settings.generation.imageServiceNotLoaded"))
            // The model managers are large dialogs of the web page; they open there.
            listOf("image", "infographic", "video", "voice", "audio", "training").forEach { k ->
                LinkRow(tr("settings.generationPanel.$k"), { nav.openWeb("/settings#settings-generation") }, web = true)
            }
        }
    }
}

@Composable
private fun MediaModelsClusters(mm: JsonObject, state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    fun save(field: String, value: String, label: String, failKey: String, model: String) =
        vm.act(P.MEDIA_MODELS, Method.POST, P.MEDIA_MODELS, body(field, value), reload = listOf(P.MEDIA_MODELS),
            fail = { Msg(key = failKey, raw = reason(it).takeIf { r -> r.isNotBlank() }, error = true) },
            ok = { r -> (r.str("error") ?: r.payload.str("error"))?.let { Msg.raw(it, error = true) } ?: Msg.of("settings.media.saved", "label" to label, "model" to model) })
    Cluster(tr("settings.generationPanel.stillsModels"), tr("settings.generationPanel.stillsModelsHelp")) {
        val profiles = mm.objs("profiles")
        val stills = mm.objs("stills_profiles").ifEmpty { profiles }
        val train = mm.objs("train_profiles").ifEmpty { profiles }
        fun label(p: JsonObject) = p.str("name") ?: p.str("id") ?: ""
        val stillsLabel = tr("settings.generationPanel.stillsModel")
        val stillsOpts = listOf("auto" to tr("settings.generationPanel.auto")) + stills.map { p ->
            (p.str("id") ?: "") to ((p.str("name") ?: p.str("id") ?: "") + (if (p.bool("recommended") == true) " ★" else "") + (if (p.bool("deprecated") == true) " " + tr("settings.generationPanel.legacy") else ""))
        }
        SelectRow(tr("settings.generationPanel.stills"), mm.str("stills_chosen")?.takeIf { it.isNotBlank() } ?: "auto", stillsOpts, { v ->
            save("stills_model", v, stillsLabel, "settings.generationPanel.stillsModelFailed", stillsOpts.firstOrNull { it.first == v }?.second ?: v)
        }, enabled = !state.isBusy(P.MEDIA_MODELS))
        val trainOpts = train.map { (it.str("id") ?: "") to label(it) }
        val castBaseLabel = tr("settings.generationPanel.castTrainBase")
        val maxLabel = tr("settings.generationPanel.maxQualityModel")
        SelectRow(tr("settings.generationPanel.castLoraBase"), mm.str("cast_train_base") ?: "zimage-turbo", trainOpts, { v ->
            save("cast_train_base", v, castBaseLabel, "settings.generationPanel.castTrainBaseFailed", trainOpts.firstOrNull { it.first == v }?.second ?: v)
        }, enabled = !state.isBusy(P.MEDIA_MODELS))
        val maxOpts = listOf("flux-dev" to "FLUX.1 Dev", "zimage-turbo" to "Z-Image Turbo")
        SelectRow(tr("settings.generationPanel.maxQuality"), mm.str("max_quality_model") ?: "flux-dev", maxOpts, { v ->
            save("max_quality_model", v, maxLabel, "settings.generationPanel.maxQualityModelFailed", maxOpts.firstOrNull { it.first == v }?.second ?: v)
        }, enabled = !state.isBusy(P.MEDIA_MODELS))
    }
    Cluster(tr("settings.generationPanel.loraStrength"), tr("settings.generationPanel.loraStrengthHelp")) {
        val strengths = mm.obj("character_lora_strength")
        listOf(Triple("zimage", "Z-Image", 0.9), Triple("sdxl", "SDXL", 0.25), Triple("flux", "FLUX", 0.9)).forEach { (key, label, def) ->
            val saved = strengths?.num(key) ?: def
            var text by rememberSaveable(saved) { mutableStateOf(saved.toString()) }
            val value = text.toDoubleOrNull()
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    text, { text = it }, Modifier.weight(1f), singleLine = true, label = { Text(label) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal, imeAction = ImeAction.Done),
                    isError = value == null || value < 0 || value > 1.5,
                )
                Pill(if (value == saved) tr("settings.generationPanel.saved") else tr("settings.generationPanel.unsaved"), if (value == saved) Tone.OK else Tone.WARN)
                TextButton(onClick = {
                    val v = value ?: return@TextButton
                    vm.act("lora:$key", Method.POST, P.MEDIA_MODELS, body("character_lora_strength_$key", v), reload = listOf(P.MEDIA_MODELS),
                        fail = { Msg(key = "settings.media.loraFailed", raw = reason(it).takeIf { r -> r.isNotBlank() }, error = true) },
                        ok = { r -> (r.str("error") ?: r.payload.str("error"))?.let { Msg.raw(it, error = true) } ?: Msg.of("settings.media.loraSaved", "model" to label, "strength" to v) })
                }, enabled = value != null && value in 0.0..1.5 && value != saved && !state.isBusy("lora:$key")) { Text(tr("settings.generalPanel.save")) }
            }
        }
    }
}

@Composable
private fun IdentityCheck(ic: JsonObject, state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    var confirmRemove by remember { mutableStateOf(false) }
    val install = ic.obj("install")
    val running = install?.str("state") == "running"
    val installed = ic.bool("installed") == true
    val size = tr("settingsAccess.identityCheck.sizeMb", "size" to (ic.int("size_mb") ?: 0))
    Cluster(tr("settings.generationPanel.identityCheck"), tr("settings.generationPanel.identityCheckHelp")) {
        Pill(
            when {
                installed -> tr("settingsAccess.identityCheck.installed")
                running -> install?.num("progress")?.let { tr("settingsAccess.identityCheck.installingPercent", "percent" to it.toInt()) } ?: tr("settingsAccess.identityCheck.installing")
                else -> tr("settingsAccess.identityCheck.notInstalled")
            },
            when { installed -> Tone.OK; running -> Tone.INFO; else -> Tone.WARN },
        )
        Hint(tr("settingsAccess.identityCheck.what", "repo" to ic.str("repo"), "license" to ic.str("license"), "size" to size, "revision" to (ic.str("revision") ?: "").take(12), "location" to ic.str("location")))
        val checks = listOf(
            when (ic.str("smoke_check")) { "embed" -> tr("settingsAccess.identityCheck.smokeEmbed", "threshold" to ic.num("smoke_threshold")); "vlm" -> tr("settingsAccess.identityCheck.smokeVlm"); else -> tr("settingsAccess.identityCheck.smokeNone") },
            if (ic.str("clip_check") == "embed") tr("settingsAccess.identityCheck.clipsEmbed", "floor" to ic.num("clip_floor")) else tr("settingsAccess.identityCheck.clipsColour"),
        )
        Hint(tr("settingsAccess.identityCheck.now", "checks" to tr("settingsAccess.identityCheck.checks", "smoke" to checks[0], "clips" to checks[1])))
        if (install?.str("state") == "failed") Hint(tr("settingsAccess.identityCheck.installFailed", "error" to install.str("error")), MaterialTheme.colorScheme.error)
        if (!installed && !running) {
            Hint(tr("settingsAccess.identityCheck.installHint", "what" to tr("settingsAccess.identityCheck.what", "repo" to ic.str("repo"), "license" to ic.str("license"), "size" to size, "revision" to (ic.str("revision") ?: "").take(12), "location" to ic.str("location"))))
            Act(tr("settingsAccess.identityCheck.install", "name" to ic.str("name"), "size" to size), {
                vm.act("identityInstall", Method.POST, "api/cast-library/identity-check/install", reload = listOf(P.IDENTITY),
                    fail = { Msg.of("settingsAccess.identityCheck.actionFailedInstall", "error" to reason(it), error = true) })
            }, busy = state.isBusy("identityInstall"), primary = true)
        }
        if (installed) Act(tr("settingsAccess.identityCheck.remove"), { confirmRemove = true }, busy = state.isBusy("identityRemove"))
    }
    if (confirmRemove) {
        ConfirmActionDialog(
            title = tr("settingsAccess.identityCheck.removeTitle", "name" to ic.str("name")),
            description = tr("settingsAccess.identityCheck.removeDescription"),
            confirmLabel = tr("settingsAccess.identityCheck.remove"),
            facts = listOf(tr("settingsAccess.identityCheck.deletes") to (ic.str("location") ?: ""), tr("settingsAccess.identityCheck.size") to size),
            reversible = true,
            onDismiss = { confirmRemove = false },
            onConfirm = {
                confirmRemove = false
                vm.act("identityRemove", Method.POST, "api/cast-library/identity-check/remove", reload = listOf(P.IDENTITY), fail = { Msg.of("settingsAccess.identityCheck.actionFailedRemove", "error" to reason(it), error = true) })
            },
        )
    }
}
