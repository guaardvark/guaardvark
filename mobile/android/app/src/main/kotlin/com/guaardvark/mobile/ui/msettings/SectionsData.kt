package com.guaardvark.mobile.ui.msettings

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.InstallCounterStatus
import com.guaardvark.mobile.net.sj.bool
import com.guaardvark.mobile.net.sj.int
import com.guaardvark.mobile.net.sj.long
import com.guaardvark.mobile.net.sj.num
import com.guaardvark.mobile.net.sj.obj
import com.guaardvark.mobile.net.sj.objs
import com.guaardvark.mobile.net.sj.str
import com.guaardvark.mobile.ui.common.ConfirmActionDialog
import com.guaardvark.mobile.ui.library.Msg
import com.guaardvark.mobile.ui.msettings.MachineSettingsViewModel.Companion.reason
import com.guaardvark.mobile.ui.msettings.MachineSettingsViewModel.Method
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.text.DateFormat
import java.util.Date

// --- Data --------------------------------------------------------------------------------------

private val COMPONENTS = listOf("clients", "documents", "projects", "tasks", "websites", "chats", "rules", "system_settings")

@Composable
fun DataSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    val context = LocalContext.current
    var creating by remember { mutableStateOf(false) }
    var restoring by remember { mutableStateOf<String?>(null) }
    var deleting by remember { mutableStateOf<String?>(null) }
    val pickRules = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        uri?.let { vm.importRules(it, describe(context, it).name) }
    }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Cluster(tr("settings.dataPanel.backups"), tr("settings.dataPanel.backupsHelp")) {
            Actions {
                Act(tr("settings.dataPanel.create"), { creating = true }, busy = state.isBusy("backupCreate"), primary = true)
                Act(tr("settingsSections.exportChats.button"), {
                    vm.act("exportChats", Method.POST, "api/chat-sessions/export",
                        fail = { Msg.of("settingsSections.exportChats.failed", "error" to reason(it), error = true) },
                        ok = { r -> Msg.of("settingsSections.exportChats.exported", "count" to (r.int("sessions") ?: 0), "messages" to (r.int("messages") ?: 0), "where" to (r.str("relative_directory") ?: "chat-exports")) })
                }, busy = state.isBusy("exportChats"))
            }
            Hint(tr("settingsSections.exportChats.tooltip"))
        }
        if (!ReadRefusal(state, P.BACKUPS, nav)) {
            Cluster(tr("backups.manageBackups.title")) {
                val list = state.body(P.BACKUPS)?.objs("backups").orEmpty()
                if (list.isEmpty() && state.body(P.BACKUPS) != null) {
                    Hint(tr("backups.manageBackups.empty"))
                    Hint(tr("backups.manageBackups.emptyHint"))
                }
                Hint(tr("backups.restoreBackup.overwriteWarning"), MaterialTheme.colorScheme.tertiary)
                list.forEach { b -> BackupRow(b, state, vm, onRestore = { restoring = it }, onDelete = { deleting = it }) }
            }
            state.body(P.BACKUP_SETTINGS)?.let { BackupLimits(it, state, vm) }
        }
        Cluster(tr("settings.dataPanel.rules"), tr("settings.dataPanel.rulesHelp")) {
            Actions {
                Act(tr("settings.dataPanel.exportRules"), { vm.exportRules() }, busy = state.isBusy("exportRules"))
                Act(tr("settings.dataPanel.import"), { pickRules.launch(arrayOf("application/json", "text/plain", "*/*")) }, busy = state.isBusy("importRules"))
            }
            Hint(tr("settings.dataPanel.importTooltip"))
        }
        InstallCounterStatus.from(state.body(P.INSTALL_COUNTER))?.let { InstallCounter(it, state, vm) }
    }
    if (creating) CreateBackupDialog(vm) { creating = false }
    restoring?.let { name ->
        ConfirmActionDialog(
            title = tr("backups.restoreBackup.title"), description = tr("backups.restoreBackup.overwriteWarning"),
            confirmLabel = tr("backups.restoreBackup.confirmRestore"), facts = listOf(tr("backups.manageBackups.restoreFromThis") to name),
            onDismiss = { restoring = null },
            onConfirm = {
                restoring = null
                vm.act("restore", Method.POST, "api/backups/restore", body("filename", name),
                    fail = { Msg.raw(reason(it), error = true) }, ok = { Msg.of("settings.backups.restored") })
            },
        )
    }
    deleting?.let { name ->
        ConfirmActionDialog(
            title = tr("dialogs.shared.delete"), description = name, confirmLabel = tr("dialogs.shared.delete"),
            onDismiss = { deleting = null },
            onConfirm = {
                deleting = null
                vm.act("del:$name", Method.DELETE, "api/backups/" + android.net.Uri.encode(name), reload = listOf(P.BACKUPS, P.BACKUP_SETTINGS), fail = { Msg.raw(reason(it), error = true) })
            },
        )
    }
}

@Composable
private fun BackupRow(b: JsonObject, state: MachineSettingsUi, vm: MachineSettingsViewModel, onRestore: (String) -> Unit, onDelete: (String) -> Unit) {
    val name = b.str("name") ?: return
    val pinned = b.bool("pinned") == true
    val type = when (b.str("type")) { "full" -> tr("backups.shared.typeFull"); "data" -> tr("backups.shared.typeData"); "code" -> tr("backups.shared.typeCode"); "auto" -> tr("backups.shared.typeAuto"); else -> b.str("type") ?: "" }
    val date = b.num("modified")?.let { DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date((it * 1000).toLong())) } ?: tr("backups.shared.unknownDate")
    Divider()
    Text(name, style = MaterialTheme.typography.bodyMedium)
    Hint(listOfNotNull(type, if (pinned) tr("backups.manageBackups.pinned") else null, sizeText(b.long("size")), date).joinToString(" · "))
    Actions {
        TextButton(onClick = {
            vm.act("pin:$name", Method.POST, "api/backups/" + android.net.Uri.encode(name) + "/pin", body("pinned", !pinned), reload = listOf(P.BACKUPS), fail = { Msg.raw(reason(it), error = true) })
        }, enabled = !state.isBusy("pin:$name")) { Text(if (pinned) tr("backups.manageBackups.unpin") else tr("backups.manageBackups.pin"), maxLines = 1) }
        TextButton(onClick = { vm.downloadBackup(name) }, enabled = !state.isBusy("dl:$name")) { Text(tr("dialogs.shared.download")) }
        TextButton(onClick = { onRestore(name) }, enabled = !state.isBusy("restore")) { Text(tr("backups.restoreBackup.restore")) }
        TextButton(onClick = { onDelete(name) }, enabled = !pinned && !state.isBusy("del:$name")) { Text(tr("dialogs.shared.delete"), color = if (pinned) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error) }
    }
    if (pinned) Hint(tr("backups.manageBackups.unpinFirst"))
}

/** InstallCounterSetting.jsx: the OUTCOME_TONE of each code; an unknown code is neutral. */
private fun installCounterTone(code: String?): Tone = when (code) {
    "counted", "already_counted", "forgotten" -> Tone.OK
    "refused", "network_error" -> Tone.WARN
    "server_error" -> Tone.ERROR
    else -> Tone.NEUTRAL
}

/**
 * Settings → Data: Count this install (InstallCounterSetting.jsx). Off unless turned on; the
 * switch waits for the machine's answer, as the web chip does, and Forget asks nothing more. The
 * body a count sends is shown as it is sent. Both writes need the machine's key from a phone
 * (MUTATION_PROTECTED_PREFIXES); a refusal shows the key notice over the section.
 */
@Composable
private fun InstallCounter(s: InstallCounterStatus, state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    val k = "settingsSections.installCounter"
    val host = s.host ?: InstallCounterStatus.DEFAULT_HOST
    val notSaved = tr("$k.notSaved")
    val busy = state.isBusy(P.INSTALL_COUNTER)
    fun send(path: String, body: JsonObject) = vm.act(
        P.INSTALL_COUNTER, Method.POST, path, body,
        fail = { e -> Msg.raw(if (e is GxError.Refused) notSaved else "$notSaved: ${reason(e)}", error = true) },
        ok = { r ->
            val next = InstallCounterStatus.from(r)
            if (next == null) Msg.raw(notSaved, error = true) else {
                vm.optimistic(P.INSTALL_COUNTER) { r }
                val code = next.result?.code
                val tone = installCounterTone(code)
                code?.let { Msg.of("$k.outcome.$it", "host" to (next.host ?: host), error = tone == Tone.WARN || tone == Tone.ERROR) }
            }
        },
    )
    Cluster(tr("$k.label"), tr("$k.help", "host" to host)) {
        ToggleRow(tr("$k.chip"), s.enabled, { n -> if (!busy) send(P.INSTALL_COUNTER, body("enabled", n)) }, help = tr("$k.chipTooltip"), enabled = !busy, tag = "install-counter-setting")
        if (s.hasId) {
            Actions {
                Act(tr("$k.forget"), { send(P.INSTALL_COUNTER + "/forget", JsonObject(emptyMap())) }, enabled = !busy, tag = "install-counter-forget")
            }
            Hint(tr("$k.forgetTooltip"))
        }
        s.shown?.let { o -> Pill(tr("$k.outcome.${o.code}", "host" to host), installCounterTone(o.code)) }
        s.bodyText?.let { text ->
            Hint(tr("$k.whatIsSent"))
            SelectionContainer {
                Text(
                    text,
                    Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainerHighest, RoundedCornerShape(4.dp))
                        .horizontalScroll(rememberScrollState()).padding(8.dp).testTag("install-counter-payload"),
                    style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, softWrap = false,
                )
            }
            if (!s.hasId) Hint(tr("$k.idLater"))
        }
    }
}

@Composable
private fun BackupLimits(s: JsonObject, state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    val k = "backups.manageBackups"
    var daily by remember(s) { mutableStateOf(s.str("backup_daily_enabled") == "true") }
    val fields = listOf("backup_keep_last" to "keepLast", "backup_max_age_days" to "maxAgeDays", "backup_max_total_gb" to "maxTotalGb", "backup_min_free_gb" to "minFreeGb")
    val values = remember(s) { fields.associate { (f, _) -> f to mutableStateOf(s.str(f).orEmpty()) } }
    val dirty = daily != (s.str("backup_daily_enabled") == "true") || fields.any { (f, _) -> values[f]!!.value != s.str(f).orEmpty() }
    Cluster(tr("$k.autoTitle"), tr("$k.autoHelp")) {
        ToggleRow(tr("$k.dailySwitch"), daily, { daily = it })
        fields.forEach { (f, label) ->
            OutlinedTextField(
                values[f]!!.value, { values[f]!!.value = it }, Modifier.fillMaxWidth(), singleLine = true,
                label = { Text(tr("$k.$label")) }, suffix = { Text(tr("$k.${label}Unit")) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
            )
        }
        s.obj("disk")?.let { d ->
            Hint(tr("$k.diskLine", "free" to sizeText(d.long("free")), "needed" to sizeText(d.long("needed"))))
            if (d.bool("ok") == false) Hint(tr("$k.diskLow"), MaterialTheme.colorScheme.error)
        }
        Act(tr("$k.save"), {
            val b = buildJsonObject {
                put("backup_daily_enabled", daily)
                fields.forEach { (f, _) -> put(f, values[f]!!.value) }
            }
            vm.act("backupLimits", Method.POST, P.BACKUP_SETTINGS, b, reload = listOf(P.BACKUP_SETTINGS),
                fail = { Msg.of("$k.saveFailed", "error" to reason(it), error = true) }, ok = { Msg.of("$k.saved") })
        }, enabled = dirty, busy = state.isBusy("backupLimits"), primary = dirty)
    }
}

@Composable
private fun CreateBackupDialog(vm: MachineSettingsViewModel, onClose: () -> Unit) {
    val k = "backups.createBackup"
    var name by remember { mutableStateOf("") }
    var type by remember { mutableStateOf<String?>(null) }
    var components by remember { mutableStateOf(setOf<String>()) }
    var plugins by remember { mutableStateOf(false) }
    val types = listOf(Triple("data", "data", "dataSubtitle"), Triple("full", "full", "fullSubtitle"), Triple("code_release", "code", "codeSubtitle"))
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(tr("$k.title")) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(tr("$k.nameLabel")) }, supportingText = { Text(tr("$k.nameHelp")) })
                Text(tr("$k.selectType"), style = MaterialTheme.typography.titleSmall)
                types.forEach { (v, key, sub) ->
                    Row(Modifier.fillMaxWidth().clickable { type = v }, verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(type == v, { type = v })
                        Column {
                            Text(tr("$k.${key}Title"))
                            Hint(tr("$k.$sub"))
                        }
                    }
                }
                type?.let { t -> Hint(tr("$k.${types.first { it.first == t }.second}Description"), MaterialTheme.colorScheme.primary) }
                if (type == "data") {
                    Text(tr("$k.selectComponents"), style = MaterialTheme.typography.bodySmall)
                    Row {
                        TextButton(onClick = { components = COMPONENTS.toSet() }) { Text(tr("$k.selectAll")) }
                        TextButton(onClick = { components = emptySet() }) { Text(tr("$k.selectNone")) }
                    }
                    COMPONENTS.forEach { c ->
                        val key = if (c == "system_settings") "systemSettings" else c
                        Row(Modifier.fillMaxWidth().clickable { components = if (c in components) components - c else components + c }, verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(c in components, { components = if (it) components + c else components - c })
                            Text(tr("$k.components.$key"))
                        }
                    }
                    Row(Modifier.fillMaxWidth().clickable { plugins = !plugins }, verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(plugins, { plugins = it })
                        Text(tr("$k.includePlugins"), style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        },
        confirmButton = {
            TextButton(enabled = type != null, onClick = {
                val t = type ?: return@TextButton
                val b = buildJsonObject {
                    put("type", t)
                    if (t == "data") put("components", if (components.isEmpty()) JsonNull else JsonArray(components.map { JsonPrimitive(it) }))
                    put("name", name)
                    put("include_plugins", plugins)
                }
                onClose()
                vm.act("backupCreate", Method.POST, "api/backups/create", b, reload = listOf(P.BACKUPS, P.BACKUP_SETTINGS),
                    fail = { Msg.raw(reason(it), error = true) }, ok = { r -> Msg.of("settings.backups.created", "file" to r.str("file")) })
            }) { Text(type?.let { t -> tr("$k.createType", "type" to tr("$k.${types.first { it.first == t }.second}Title")) } ?: tr("$k.selectTypeButton")) }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(tr("dialogs.shared.cancel")) } },
    )
}

// --- Danger ------------------------------------------------------------------------------------

@Composable
fun DangerSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    var dialog by remember { mutableStateOf<String?>(null) }
    // The counts read when the dialog opens; null when that read failed, so the dialog says so.
    var counts by remember { mutableStateOf<JsonObject?>(null) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val memoryCount = state.body(P.MEMORY_COUNT)?.let { it.int("total") ?: it.obj("data")?.int("total") }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Cluster(tr("settings.dangerPanel.title"), null) {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Act(tr("settings.dangerPanel.clearChat"), { scope.launch { counts = vm.read(P.CHAT_COUNTS); dialog = "chat" } }, destructive = true, busy = state.isBusy("clearChat"))
                Act(tr("settings.dangerPanel.deleteHistory"), { scope.launch { counts = vm.read(P.HISTORY); dialog = "history" } }, destructive = true, busy = state.isBusy("history"))
                Act(tr("settings.dangerPanel.clearMemory"), { dialog = "memory" }, enabled = (memoryCount ?: 0) > 0, destructive = true, busy = state.isBusy("clearMemory"))
                Act(tr("settings.dangerPanel.rebuildIndex"), { dialog = "rebuild" }, destructive = true, busy = state.isBusy("rebuild"))
                Act(tr("settings.dangerPanel.clearLearned"), { dialog = "rules" }, destructive = true, busy = state.isBusy("learning"))
                Hint(tr("settings.dangerPanel.clearLearnedTooltip"))
                Act(tr("settings.dangerPanel.clearLog"), { dialog = "log" }, destructive = true, busy = state.isBusy("learning"))
                Hint(tr("settings.dangerPanel.clearLogTooltip"))
                Divider()
                Act(tr("settings.dangerPanel.reboot"), { dialog = "reboot" }, destructive = true, enabled = state.restart == null)
                Act(tr("settings.dangerPanel.killSwitch"), nav.openStatus, destructive = true)
            }
        }
    }
    val d = "settings.dialogs"
    when (dialog) {
        "chat" -> {
            val c = counts
            ConfirmActionDialog(
                title = tr("$d.clearChatTitle"), description = tr("$d.clearChatDescription"), confirmLabel = tr("$d.clearChatConfirm"),
                facts = if (c == null) emptyList() else listOf(
                    tr("$d.messages") to (c.int("messages") ?: 0).toString(), tr("$d.sessions") to (c.int("sessions") ?: 0).toString(),
                    tr("$d.cachedFiles") to ((c.int("context_files") ?: 0) + (c.int("conversation_files") ?: 0)).toString(),
                ),
                keeps = tr("$d.clearChatKeeps"), busy = state.isBusy("clearChat"),
                onDismiss = { dialog = null },
                onConfirm = {
                    dialog = null
                    vm.act("clearChat", Method.DELETE, "api/enhanced-chat/history/all",
                        fail = { Msg.of("settings.data.chatClearFailed", "error" to reason(it), error = true) },
                        ok = { r -> r.str("message")?.let { Msg.raw(it) } ?: Msg.of("settings.data.chatCleared") })
                },
            )
        }
        "history" -> DeleteHistoryDialog(counts, state, vm) { dialog = null }
        "memory" -> ConfirmActionDialog(
            title = tr("$d.clearMemoryTitle"), description = tr("$d.clearMemoryDescription"), confirmLabel = tr("$d.clearMemoryConfirm"),
            facts = memoryCount?.let { listOf(tr("$d.activeMemories") to it.toString()) } ?: emptyList(),
            keeps = tr("$d.clearMemoryKeeps"),
            onDismiss = { dialog = null },
            onConfirm = {
                dialog = null
                vm.act("clearMemory", Method.DELETE, "api/memory/clear", body("confirmation", "CLEAR_MEMORIES"), reload = listOf(P.MEMORY_COUNT),
                    fail = { Msg.of("settings.memory.clearFailed", "error" to reason(it), error = true) }, ok = { Msg.of("settings.memory.cleared") })
            },
        )
        "rules", "log" -> {
            val rules = dialog == "rules"
            ConfirmActionDialog(
                title = tr(if (rules) "$d.clearRulesTitle" else "$d.clearLogTitle"), description = tr(if (rules) "$d.clearRulesDescription" else "$d.clearLogDescription"),
                confirmLabel = tr(if (rules) "$d.clearRulesConfirm" else "$d.clearLogConfirm"), keeps = tr(if (rules) "$d.clearRulesKeeps" else "$d.clearLogKeeps"),
                onDismiss = { dialog = null },
                onConfirm = {
                    dialog = null
                    vm.act("learning", if (rules) Method.DELETE else Method.POST, if (rules) "api/rules/learned" else "api/settings/clear_behavior_log",
                        fail = { Msg.of("settings.learning.clearFailed", "error" to reason(it), error = true) },
                        ok = { r -> r.str("error")?.let { Msg.of("settings.learning.clearFailed", "error" to it, error = true) } ?: r.str("message")?.let { Msg.raw(it) } ?: Msg.of(if (rules) "settings.learning.rulesCleared" else "settings.learning.logCleared") })
                },
            )
        }
        "rebuild" -> RebuildIndexDialog(state, vm, onClose = { dialog = null }, onPurge = { dialog = "purge" })
        "purge" -> PurgeIndexDialog(vm) { dialog = null }
        "reboot" -> ConfirmActionDialog(
            title = tr("$d.rebootTitle"), description = tr("$d.rebootDescription"), confirmLabel = tr("$d.rebootConfirm"), keeps = tr("$d.rebootKeeps"),
            onDismiss = { dialog = null },
            onConfirm = { dialog = null; vm.restart() },
        )
    }
}

@Composable
private fun DeleteHistoryDialog(c: JsonObject?, state: MachineSettingsUi, vm: MachineSettingsViewModel, onClose: () -> Unit) {
    val k = "settings.deleteHistory"
    var include by remember { mutableStateOf(setOf<String>()) }
    fun files(o: JsonObject?) = o?.int("files") ?: 0
    val facts = if (c == null) emptyList() else listOf(
        tr("$k.images") to tr("$k.imagesValue", "batches" to (c.obj("images")?.int("batches") ?: 0), "files" to files(c.obj("images")), "size" to sizeText(c.obj("images")?.long("bytes"))),
        tr("$k.videos") to tr("$k.imagesValue", "batches" to (c.obj("videos")?.int("batches") ?: 0), "files" to files(c.obj("videos")), "size" to sizeText(c.obj("videos")?.long("bytes"))),
        tr("$k.loose") to tr("$k.filesValue", "files" to files(c.obj("loose")), "size" to sizeText(c.obj("loose")?.long("bytes"))),
        tr("$k.infographics") to tr("$k.filesValue", "files" to files(c.obj("infographics")), "size" to sizeText(c.obj("infographics")?.long("bytes"))),
    ) + listOf("toolOutputs" to "tool_outputs", "narrations" to "narrations", "upscales" to "upscales", "previews" to "previews").map { (label, key) ->
        tr("$k.$label") to tr("$k.filesValue", "files" to files(c.obj(key)), "size" to sizeText(c.obj(key)?.long("bytes")))
    } + listOf(
        tr("$k.audio") to tr("$k.audioValue", "files" to files(c.obj("audio")), "jobs" to (c.obj("audio")?.int("jobs") ?: 0), "size" to sizeText(c.obj("audio")?.long("bytes"))),
        tr("$k.comfy") to tr("$k.comfyValue", "output" to files(c.obj("comfyui")?.obj("output")), "input" to files(c.obj("comfyui")?.obj("input")) + files(c.obj("comfyui")?.obj("staging")), "size" to sizeText(c.obj("comfyui")?.long("bytes"))),
        tr("$k.database") to tr("$k.databaseValue", "documents" to (c.obj("db")?.int("documents") ?: 0), "folders" to (c.obj("db")?.int("folders") ?: 0), "jobs" to (c.obj("db")?.int("job_history") ?: 0)),
    )
    fun running(key: String) = (c?.obj(key)?.get("running") as? JsonArray)?.isNotEmpty() == true
    val description = buildString {
        append(tr("$k.description"))
        if (running("images") || running("videos") || running("audio")) append(" " + tr("$k.runningSkipped"))
        if ((c?.obj("comfyui")?.get("running") as? JsonArray)?.isNotEmpty() == true) append(" " + tr("$k.comfyRendering"))
        if ((c?.obj("upscales")?.num("running") ?: 0.0) > 0) append(" " + tr("$k.upscaleRunning"))
        if (c == null) append(" " + tr("$k.countsUnavailable"))
    }
    ConfirmActionDialog(
        title = tr("$k.title"), description = description, confirmLabel = tr("$k.confirm"), facts = facts, keeps = tr("$k.keeps"),
        busy = state.isBusy("history"),
        extra = {
            Column {
                Text(tr("$k.optionalTitle"), style = MaterialTheme.typography.labelSmall)
                listOf("productions" to "optionalProductions", "music_videos" to "optionalMusicVideos", "cast_samples" to "optionalCastSamples").forEach { (kind, label) ->
                    val n = c?.obj("optional")?.obj(kind)
                    val text = tr("$k.$label") +
                        (n?.let { " · " + tr("$k.optionalValue", "items" to (it.int("items") ?: 0), "files" to (it.int("files") ?: 0), "size" to sizeText(it.long("bytes"))) } ?: "") +
                        ((n?.int("running") ?: 0).takeIf { it > 0 }?.let { " · " + tr("$k.optionalRunning", "count" to it) } ?: "")
                    Row(Modifier.fillMaxWidth().clickable { include = if (kind in include) include - kind else include + kind }, verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(kind in include, { include = if (it) include + kind else include - kind })
                        Text(text, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        },
        onDismiss = onClose,
        onConfirm = {
            onClose()
            vm.say(Msg.of("settings.history.deleting"))
            vm.act("history", Method.DELETE, P.HISTORY, JsonObject(mapOf("include" to JsonArray(include.map { JsonPrimitive(it) }))),
                fail = { Msg.of("settings.history.failed", "error" to reason(it), error = true) },
                ok = { r -> historyMessage(r) })
        },
    )
}

/** handleConfirmDeleteHistory's summary of what went, what was skipped and what failed. */
private fun historyMessage(r: JsonObject): Msg {
    val del = r.obj("deleted")
    fun files(key: String) = del?.obj(key)?.int("files") ?: 0
    val parts = buildList {
        (del?.obj("images")?.int("batches") ?: 0).takeIf { it > 0 }?.let { add(Msg.of("settings.history.imageBatches", "count" to it)) }
        (del?.obj("videos")?.int("batches") ?: 0).takeIf { it > 0 }?.let { add(Msg.of("settings.history.videoBatches", "count" to it)) }
        files("loose").takeIf { it > 0 }?.let { add(Msg.of("settings.history.looseFiles", "count" to it)) }
        files("infographics").takeIf { it > 0 }?.let { add(Msg.of("settings.history.infographics", "count" to it)) }
        val af = files("audio"); val aj = del?.obj("audio")?.int("jobs") ?: 0
        if (af > 0 || aj > 0) add(Msg.of("settings.history.audio", "files" to af, "jobs" to aj))
        (files("tool_outputs") + files("narrations") + files("upscales") + files("previews")).takeIf { it > 0 }?.let { add(Msg.of("settings.history.otherFiles", "count" to it)) }
        (del?.obj("optional")?.values?.sumOf { (it as? JsonObject)?.int("items") ?: 0 } ?: 0).takeIf { it > 0 }?.let { add(Msg.of("settings.history.projects", "count" to it)) }
        val comfy = del?.obj("comfyui")?.let { (it.obj("output")?.int("files") ?: 0) + (it.obj("input")?.int("files") ?: 0) + (it.obj("staging")?.int("files") ?: 0) } ?: 0
        if (comfy > 0) add(Msg.of("settings.history.comfyFiles", "count" to comfy))
        val rows = (del?.int("documents") ?: 0) + (del?.int("folders") ?: 0) + (del?.int("job_history") ?: 0)
        if (rows > 0) add(Msg.of("settings.history.dbRows", "count" to rows))
    }
    val skipped = r.obj("skipped")
    val skippedCount = listOf("images", "videos", "audio").sumOf { (skipped?.get(it) as? JsonArray)?.size ?: 0 } + (skipped?.int("upscales") ?: 0)
    val comfyRunning = (skipped?.get("comfyui") as? JsonArray)?.size ?: 0
    val errors = (r["errors"] as? JsonArray).orEmpty()
    val msgs = buildList {
        add(if (parts.isEmpty()) Msg.of("settings.history.nothing") else Msg(key = "settings.history.deleted", args = mapOf("items" to DetailsArg(parts), "size" to SizeArg(r.long("bytes_freed")))))
        if (skippedCount > 0) add(Msg.of("settings.history.skipped", "count" to skippedCount))
        if (comfyRunning > 0) add(Msg.of("settings.history.comfyRendering", "count" to comfyRunning))
        if (r.bool("sidecar_available") == false) add(Msg.of("settings.history.audioNotRunning"))
        if (errors.isNotEmpty()) add(Msg.of("settings.history.errors", "count" to errors.size, "error" to errors.first().toString().trim('"')))
    }
    return Msg(key = JOINED, args = mapOf("parts" to msgs), error = errors.isNotEmpty())
}

/** A byte count the screen formats with the web UI's units when the message is shown. */
data class SizeArg(val bytes: Long?)

@Composable
private fun RebuildIndexDialog(state: MachineSettingsUi, vm: MachineSettingsViewModel, onClose: () -> Unit, onPurge: () -> Unit) {
    val k = "settingsSections.rebuildIndex"
    val profiles = state.data(P.PROFILES)?.objs("profiles").orEmpty()
    var scope by remember { mutableStateOf("profile") }
    var profile by remember { mutableStateOf(profiles.firstOrNull { it.bool("active") == true }?.str("name") ?: profiles.firstOrNull()?.str("name")) }
    val chosen = profiles.firstOrNull { it.str("name") == profile }
    val nothingBuilt = scope == "profile" && chosen?.obj("projection")?.bool("exists") != true
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(tr("$k.title"), color = MaterialTheme.colorScheme.error) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(tr("$k.intro"), style = MaterialTheme.typography.bodyMedium)
                listOf("profile" to "oneProfile", "all" to "everything", "documents" to "someDocuments").forEach { (v, key) ->
                    Row(Modifier.fillMaxWidth().clickable { scope = v }, verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(scope == v, { scope = v })
                        Text(tr("$k.$key"), style = MaterialTheme.typography.bodyMedium)
                    }
                }
                if (scope == "profile") {
                    SelectRow(tr("$k.oneProfile"), profile, profiles.map { p ->
                        val proj = p.obj("projection")
                        (p.str("name") ?: "") to ((p.str("name") ?: "") + " · " + if (proj?.bool("exists") == true) tr("settingsSections.indexProfiles.projection", "rows" to "%,d".format(proj.long("rows") ?: 0), "size" to sizeText(proj.long("size_bytes"))) else tr("settingsSections.indexProfiles.notBuilt"))
                    }, { profile = it })
                    if (nothingBuilt) Hint(tr("$k.nothingBuilt"))
                }
                if (scope != "documents") Hint(tr("$k.cannotUndo"), MaterialTheme.colorScheme.error)
            }
        },
        confirmButton = {
            TextButton(enabled = !nothingBuilt, onClick = {
                onClose()
                when (scope) {
                    "documents" -> onPurge()
                    "profile" -> {
                        val name = profile ?: return@TextButton
                        vm.act("rebuild", Method.POST, "api/settings/index_profiles/" + android.net.Uri.encode(name) + "/rebuild", reload = listOf(P.PROFILES),
                            fail = { Msg.of("$k.failed", "error" to reason(it), error = true) }, ok = { Msg.of("$k.clearedProfile", "profile" to name) })
                    }
                    else -> vm.act("rebuild", Method.POST, "api/meta/reset-index", reload = listOf(P.PROFILES),
                        fail = { Msg.of("$k.failed", "error" to reason(it), error = true) }, ok = { r -> r.str("message")?.let { Msg.raw(it) } ?: Msg.of("$k.clearedAll") })
                }
            }) {
                Text(when (scope) { "documents" -> tr("$k.chooseDocuments"); "profile" -> tr("$k.clearIndex"); else -> tr("$k.clearEverything") }, color = if (scope == "documents") MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error)
            }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(tr("$k.cancel")) } },
    )
}

@Composable
private fun PurgeIndexDialog(vm: MachineSettingsViewModel, onClose: () -> Unit) {
    val k = "backups.purgeIndex"
    var docs by remember { mutableStateOf(false) }
    var emb by remember { mutableStateOf(false) }
    var meta by remember { mutableStateOf(false) }
    var from by remember { mutableStateOf("") }
    var to by remember { mutableStateOf("") }
    val purgeFailed = tr("settings.index.purgeFailed")
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(tr("$k.title")) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(tr("$k.intro"), style = MaterialTheme.typography.bodyMedium)
                listOf(Triple("indexedDocuments", docs) { v: Boolean -> docs = v }, Triple("embeddings", emb) { v: Boolean -> emb = v }, Triple("metadata", meta) { v: Boolean -> meta = v }).forEach { (key, on, set) ->
                    Row(Modifier.fillMaxWidth().clickable { set(!on) }, verticalAlignment = Alignment.CenterVertically) { Checkbox(on, set); Text(tr("$k.$key")) }
                }
                OutlinedTextField(from, { from = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(tr("$k.fromDate")) }, placeholder = { Text("YYYY-MM-DD") })
                OutlinedTextField(to, { to = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(tr("$k.toDate")) }, placeholder = { Text("YYYY-MM-DD") })
            }
        },
        confirmButton = {
            TextButton(enabled = docs || emb || meta, onClick = {
                onClose()
                vm.say(Msg.of("settings.index.purging"))
                vm.act("purge", Method.POST, "api/meta/purge-index", buildJsonObject {
                    put("purgeDocuments", docs); put("purgeEmbeddings", emb); put("purgeMetadata", meta); put("afterDate", from.trim()); put("beforeDate", to.trim())
                }, reload = listOf(P.PROFILES),
                    fail = { Msg.of("settings.actions.failed", "action" to purgeFailed, "error" to reason(it), error = true) },
                    ok = { r -> r.str("message")?.let { Msg.raw(it) } ?: Msg.of("settings.index.purged") })
            }) { Text(tr("$k.purge"), color = MaterialTheme.colorScheme.error) }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(tr("dialogs.shared.cancel")) } },
    )
}

// --- Developer and About -----------------------------------------------------------------------

@Composable
fun DeveloperSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    var confirmCache by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Cluster(tr("settings.developerPanel.title")) {
            state.data(P.ADV_DEBUG)?.let { d ->
                ToggleRow(tr("settings.developerPanel.verbose"), d.bool("advanced_debug") == true, { n ->
                    vm.flip(P.ADV_DEBUG, "advanced_debug", n, Msg.of("settings.toggles.verboseOn"), Msg.of("settings.toggles.verboseOff"), { e -> Msg.of("settings.toggles.saveFailed", "error" to e, error = true) })
                }, help = tr("settings.developerPanel.verboseTooltip"))
            }
            state.data(P.LLM_DEBUG)?.let { d ->
                ToggleRow(tr("settings.developerPanel.llmDebug"), d.bool("llm_debug") == true, { n ->
                    vm.flip(P.LLM_DEBUG, "llm_debug", n, Msg.of("settings.toggles.llmDebugOn"), Msg.of("settings.toggles.llmDebugOff"), { e -> Msg.of("settings.toggles.saveFailed", "error" to e, error = true) })
                }, help = tr("settings.developerPanel.llmDebugTooltip"))
            }
            Act(tr("settings.developerPanel.clearCache"), { confirmCache = true }, busy = state.isBusy("pycache"))
            Hint(tr("settings.developerPanel.clearCacheTooltip"))
            LinkRow(tr("settings.developerPanel.diagnostics"), nav.openDashboard)
        }
    }
    if (confirmCache) {
        AlertDialog(
            onDismissRequest = { confirmCache = false },
            text = { Text(tr("settings.pycache.confirm")) },
            confirmButton = {
                TextButton(onClick = {
                    confirmCache = false
                    vm.say(Msg.of("settings.pycache.clearing"))
                    vm.act("pycache", Method.POST, "api/meta/clear-pycache",
                        fail = { Msg.of("settings.pycache.failed", "error" to reason(it), error = true) },
                        ok = { r -> pycacheMessage(r) })
                }) { Text(tr("common.ok")) }
            },
            dismissButton = { TextButton(onClick = { confirmCache = false }) { Text(tr("common.cancel")) } },
        )
    }
}

private fun pycacheMessage(r: JsonObject): Msg {
    val st = r.obj("statistics")
    val parts = buildList {
        add(r.str("message")?.let { Msg.raw(it) } ?: Msg.of("settings.pycache.cleared"))
        st?.let { s ->
            val details = listOfNotNull(
                s.int("directories_cleaned")?.let { Msg.of("settings.pycache.directories", "count" to it) },
                s.int("pyc_files_deleted")?.let { Msg.of("settings.pycache.pycFiles", "count" to it) },
                s.int("cache_files_deleted")?.let { Msg.of("settings.pycache.cacheFiles", "count" to it) },
                s.str("size_formatted")?.let { Msg.of("settings.pycache.freed", "size" to it) },
                r.int("modules_purged_count")?.let { Msg.of("settings.pycache.modules", "count" to it) },
            )
            if (details.isNotEmpty()) add(Msg(key = "settings.pycache.summary", args = mapOf("details" to DetailsArg(details))))
        }
        val locations = (r["locations_cleaned"] as? JsonArray).orEmpty().map { it.toString().trim('"') }
        if (locations.isNotEmpty()) add(if (locations.size <= 5) Msg.of("settings.pycache.locations", "locations" to locations.joinToString(", ")) else Msg.of("settings.pycache.locationCount", "count" to locations.size))
        (r["errors"] as? JsonArray)?.takeIf { it.isNotEmpty() }?.let { add(Msg.of("settings.pycache.errorsNote", "count" to it.size)) }
    }
    return Msg(key = JOINED, args = mapOf("parts" to parts), error = r.str("warning") != null)
}

/** Messages joined with ", " inside another message (the cache summary's details). */
data class DetailsArg(val parts: List<Msg>)

@Composable
fun AboutSection(state: MachineSettingsUi) {
    val uri = LocalUriHandler.current
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        state.data(P.VERSION)?.str("version")?.let { Text("v$it", style = MaterialTheme.typography.titleMedium) }
        Cluster(tr("settings.aboutPanel.support"), tr("settings.aboutPanel.supportHelp")) {
            // config/brand.jsx supportLinks; opened in the phone's browser.
            listOf(
                tr("settings.aboutPanel.starOnGithub") to "https://github.com/guaardvark/guaardvark",
                tr("settings.aboutPanel.sponsors") to "https://github.com/sponsors/guaardvark",
                "Buy me a coffee" to "https://www.buymeacoffee.com/guaardvark",
                "Ko-fi" to "https://ko-fi.com/albenze",
                "PayPal" to "https://paypal.me/albenze",
                "Venmo" to "https://venmo.com/albenze",
                "Cash App" to "https://cash.app/\$DeanAlbenze",
            ).forEach { (label, url) -> LinkRow(label, { runCatching { uri.openUri(url) } }, web = true) }
        }
    }
}
