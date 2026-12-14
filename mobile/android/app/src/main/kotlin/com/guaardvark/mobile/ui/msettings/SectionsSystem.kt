package com.guaardvark.mobile.ui.msettings

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.sj.bool
import com.guaardvark.mobile.net.sj.int
import com.guaardvark.mobile.net.sj.long
import com.guaardvark.mobile.net.sj.num
import com.guaardvark.mobile.net.sj.obj
import com.guaardvark.mobile.net.sj.objs
import com.guaardvark.mobile.net.sj.payload
import com.guaardvark.mobile.net.sj.str
import com.guaardvark.mobile.net.sj.strings
import com.guaardvark.mobile.ui.common.ConfirmActionDialog
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.library.Msg
import com.guaardvark.mobile.ui.msettings.MachineSettingsViewModel.Companion.reason
import com.guaardvark.mobile.ui.msettings.MachineSettingsViewModel.Method
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** A read the machine refused: the key notice in place of that part of the section. */
@Composable
fun ReadRefusal(state: MachineSettingsUi, path: String, nav: SettingsNav): Boolean {
    val e = state.failed[path] as? GxError.Refused ?: return false
    RefusalNotice(e, nav.addKey)
    return true
}

// --- Knowledge ---------------------------------------------------------------------------------

@Composable
fun KnowledgeSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    var editing by remember { mutableStateOf<JsonObject?>(null) }
    var confirmSummaries by remember { mutableStateOf(false) }
    val optimizeFailed = tr("settings.knowledgePanel.optimizeFailed")
    val summariesFailed = tr("settings.knowledgePanel.summariesFailed")
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Cluster(tr("settings.knowledgePanel.profiles"), tr("settings.knowledgePanel.profilesHelp")) {
            val profiles = state.data(P.PROFILES)?.objs("profiles").orEmpty()
            profiles.forEach { p ->
                val name = p.str("name").orEmpty()
                val proj = p.obj("projection")
                val note = if (proj?.bool("exists") == true) tr("settingsSections.indexProfiles.projection", "rows" to "%,d".format(proj.long("rows") ?: 0), "size" to sizeText(proj.long("size_bytes")))
                else tr("settingsSections.indexProfiles.notBuilt")
                val active = p.bool("active") == true
                val help = listOfNotNull(
                    p.str("description"),
                    tr("settingsSections.indexProfiles.settingsSummary", "topK" to p.int("top_k"), "window" to p.int("context_window_chunks"),
                        "rerank" to if (p.bool("rerank") == true) tr("settingsSections.indexProfiles.rerankOn") else tr("settingsSections.indexProfiles.rerankOff")),
                    if (active) tr("settingsSections.indexProfiles.activeNote") else tr("settingsSections.indexProfiles.inactiveNote"),
                ).joinToString(" ")
                ToggleRow(name, active, { on ->
                    val names = profiles.filter { (it.bool("active") == true && it.str("name") != name) }.mapNotNull { it.str("name") } + if (on) listOf(name) else emptyList()
                    vm.act("profiles", Method.POST, P.PROFILES, JsonObject(mapOf("active" to JsonArray(names.map { JsonPrimitive(it) }))), reload = listOf(P.PROFILES),
                        fail = { Msg.of("settingsSections.indexProfiles.updateProfilesFailed", error = true) },
                        ok = { Msg.of(if (on) "settingsSections.indexProfiles.activated" else "settingsSections.indexProfiles.deactivated", "name" to name) })
                }, help = help, note = note, enabled = !state.isBusy("profiles"), onSettings = { editing = p })
                Divider()
            }
        }
        Cluster(tr("settings.knowledgePanel.indexing"), tr("settings.knowledgePanel.indexingHelp")) {
            val paused = state.body(P.PAUSED)?.bool("paused") == true
            ToggleRow(tr("settings.knowledgePanel.paused"), paused, { on ->
                vm.act("pause", Method.POST, if (on) "api/index/pause" else "api/index/resume", reload = listOf(P.PAUSED),
                    fail = { Msg.of("settings.indexing.pauseFailed", "error" to reason(it), error = true) },
                    ok = { Msg.of(if (on) "settings.indexing.paused" else "settings.indexing.resumed") })
            }, help = tr("settings.knowledgePanel.pausedTooltip"), enabled = !state.isBusy("pause"))
            Actions {
                Act(tr("settings.knowledgePanel.optimize"), {
                    vm.say(Msg.of("settings.knowledgePanel.optimizing"))
                    vm.act("optimize", Method.POST, "api/meta/optimize-index",
                        fail = { Msg.of("settings.actions.failed", "action" to optimizeFailed, "error" to reason(it), error = true) },
                        ok = { r -> r.str("message")?.let { Msg.raw(it) } ?: Msg.of("settings.knowledgePanel.optimized") })
                }, busy = state.isBusy("optimize"))
                Act(tr("settings.knowledgePanel.summaries"), { confirmSummaries = true }, busy = state.isBusy("summaries"))
                Act(tr("settings.knowledgePanel.pending"), {
                    vm.act("pending", Method.POST, "api/index/resume-pending",
                        fail = { Msg.of("settings.knowledgePanel.pendingFailed", "error" to reason(it), error = true) },
                        ok = { r -> r.str("message")?.let { Msg.raw(it) } ?: Msg.of("settings.knowledgePanel.pendingQueued") })
                }, enabled = !paused, busy = state.isBusy("pending"))
            }
            Hint(tr("settings.knowledgePanel.optimizeTooltip"))
            Hint(tr("settings.knowledgePanel.summariesTooltip"))
            Hint(if (paused) tr("settings.knowledgePanel.pendingPausedTooltip") else tr("settings.knowledgePanel.pendingTooltip"))
        }
        state.body(P.RERANKER)?.let { ModelInstall(it, "settings.knowledgePanel.reranker", "settings.knowledgePanel.rerankerHelp", "settingsSections.reranker", "api/meta/reranker/install", P.RERANKER, state, vm) }
        state.body(P.DOCLING)?.let { ModelInstall(it, "settings.knowledgePanel.doclingModels", "settings.knowledgePanel.doclingModelsHelp", "settingsSections.doclingModels", "api/meta/docling/install", P.DOCLING, state, vm) }
        state.body(P.AUTORESEARCH)?.let { ar ->
            Cluster(tr("settings.knowledgePanel.autoresearch"), tr("settings.knowledgePanel.autoresearchHelp")) {
                val on = ar.str("rag_autoresearch_auto_enabled") == "true"
                ToggleRow(tr("settings.knowledgePanel.nightly"), on, { n ->
                    vm.optimistic(P.AUTORESEARCH) { JsonObject(it + ("rag_autoresearch_auto_enabled" to JsonPrimitive(n.toString()))) }
                    vm.act("autoresearch", Method.PUT, P.AUTORESEARCH, body("rag_autoresearch_auto_enabled", n.toString()), reload = listOf(P.AUTORESEARCH),
                        fail = { Msg.of("settings.knowledge.autoresearchSaveFailed", error = true) })
                }, help = tr("settings.knowledgePanel.nightlyTooltip"), note = ar.str("autoresearch_nightly_window"))
                LinkRow(tr("settings.knowledgePanel.autoresearchLink"), { nav.openWeb("/autoresearch") }, web = true)
                LinkRow(tr("settings.knowledgePanel.retrievalHealth"), nav.openDashboard)
            }
        }
    }
    if (confirmSummaries) {
        AlertDialog(
            onDismissRequest = { confirmSummaries = false },
            text = { Text(tr("settings.knowledgePanel.summariesConfirm")) },
            confirmButton = {
                TextButton(onClick = {
                    confirmSummaries = false
                    vm.say(Msg.of("settings.knowledgePanel.summariesQueuing"))
                    vm.act("summaries", Method.POST, "api/index/build-corpus-summaries", body("replace", true),
                        fail = { Msg.of("settings.actions.failed", "action" to summariesFailed, "error" to reason(it), error = true) },
                        ok = { r -> r.str("message")?.let { Msg.raw(it) } ?: Msg.of("settings.knowledgePanel.summariesQueued") })
                }) { Text(tr("common.ok")) }
            },
            dismissButton = { TextButton(onClick = { confirmSummaries = false }) { Text(tr("common.cancel")) } },
        )
    }
    editing?.let { p -> ProfileEditDialog(p, vm) { editing = null } }
}

/** RerankerControl and DoclingModelsControl: status, and Install behind its button with what it downloads. */
@Composable
private fun ModelInstall(s: JsonObject, labelKey: String, helpKey: String, keys: String, installPath: String, path: String, state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    val install = s.obj("install")
    val running = install?.str("state") == "running"
    val size = s.num("size_gb")?.let { tr("$keys.size", "size" to it) }
    Cluster(tr(labelKey), tr(helpKey)) {
        when {
            s.bool("enabled") == false -> { Pill(tr("$keys.off"), Tone.NEUTRAL); Hint(tr("$keys.offTooltip")) }
            s.bool("installed") == true -> {
                Pill(tr("$keys.installed"), Tone.OK)
                s.str("model")?.let { Hint(it) }
                s.str("load_error")?.let { Hint(tr("$keys.loadFailed", "error" to it), MaterialTheme.colorScheme.error) }
            }
            else -> {
                Pill(
                    when {
                        running && install?.num("progress") != null -> tr("$keys.installingPercent", "percent" to install.num("progress")!!.toInt())
                        running -> tr("$keys.installingGb", "size" to (install?.num("downloaded_gb") ?: 0.0))
                        else -> tr("$keys.notInstalled")
                    },
                    if (running) Tone.INFO else Tone.WARN,
                )
                if (running) LinearProgressIndicator(Modifier.fillMaxWidth())
                if (!running) {
                    Act(if (size != null) tr("$keys.installWithSize", "size" to size) else tr("$keys.install"), {
                        vm.act(installPath, Method.POST, installPath, reload = listOf(path), fail = { Msg.of("$keys.installStartFailed", "error" to reason(it), error = true) })
                    }, busy = state.isBusy(installPath), primary = true)
                    Hint(if (size != null) tr("$keys.downloadTooltipWithSize", "model" to s.str("model"), "size" to size) else tr("$keys.downloadTooltip", "model" to s.str("model")))
                }
                if (install?.str("state") == "failed") Hint(tr("$keys.installFailed", "error" to install.str("error")), MaterialTheme.colorScheme.error)
            }
        }
    }
}

@Composable
private fun ProfileEditDialog(p: JsonObject, vm: MachineSettingsViewModel, onClose: () -> Unit) {
    var desc by remember { mutableStateOf(p.str("description").orEmpty()) }
    var topK by remember { mutableStateOf((p.int("top_k") ?: 5).toString()) }
    var window by remember { mutableStateOf((p.int("context_window_chunks") ?: 3).toString()) }
    var rerank by remember { mutableStateOf(p.bool("rerank") == true) }
    val dirty = desc != p.str("description").orEmpty() || topK != (p.int("top_k") ?: 5).toString() || window != (p.int("context_window_chunks") ?: 3).toString() || rerank != (p.bool("rerank") == true)
    val k = "settingsSections.indexProfileEdit"
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(tr("$k.title", "name" to p.str("name"))) },
        text = {
            Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(desc, { desc = it }, Modifier.fillMaxWidth(), label = { Text(tr("$k.description")) })
                Text(tr("$k.retrieval"), style = MaterialTheme.typography.titleSmall)
                Hint(tr("$k.retrievalNote"))
                OutlinedTextField(topK, { topK = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text("top_k") }, supportingText = { Text(tr("$k.topKHelp")) }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                OutlinedTextField(window, { window = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(tr("$k.contextWindow")) }, supportingText = { Text(tr("$k.contextWindowHelp")) }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                ToggleRow(tr("$k.rerank"), rerank, { rerank = it }, help = tr("$k.rerankTooltip"))
                Text(tr("$k.recorded"), style = MaterialTheme.typography.titleSmall)
                Hint(tr("$k.recordedNote"))
                Hint(tr("$k.embeddingModel") + ": " + (p.str("embedding_model") ?: tr("$k.globalModel")))
                Hint(tr("$k.vectorWidth") + ": " + (p.int("embed_dim")?.let { "${it}d" } ?: tr("$k.notBuiltYet")))
                Hint(tr("$k.chunking") + ": " + (p.str("chunk_strategy") ?: "auto") + " · " + tr("$k.chunkChars", "chars" to (p.int("chunk_chars") ?: 600)))
            }
        },
        confirmButton = {
            TextButton(enabled = dirty, onClick = {
                val profile = JsonObject(p.filterKeys { it != "projection" } + mapOf(
                    "description" to JsonPrimitive(desc),
                    "top_k" to JsonPrimitive((topK.toIntOrNull() ?: 5).coerceIn(1, 50)),
                    "context_window_chunks" to JsonPrimitive((window.toIntOrNull() ?: 3).coerceIn(0, 20)),
                    "rerank" to JsonPrimitive(rerank),
                ))
                onClose()
                vm.act("profiles", Method.POST, P.PROFILES, JsonObject(mapOf("profile" to profile)), reload = listOf(P.PROFILES),
                    fail = { Msg.of("$k.saveFailed", "error" to reason(it), error = true) },
                    ok = { Msg.of("$k.saved", "name" to p.str("name")) })
            }) { Text(tr("$k.save")) }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(tr("$k.cancel")) } },
    )
}

// --- Agents ------------------------------------------------------------------------------------

@Composable
fun AgentsSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        UncleClaude(state, vm, nav)
        state.data(P.INBOUND)?.let { InboundGuard(it, state, vm, nav) }
        Cluster(tr("settings.agentsPanel.memory"), tr("settings.agentsPanel.memoryHelp")) {
            val count = state.body(P.MEMORY_COUNT)?.let { it.payload.int("total") ?: it.int("total") }
            Pill(if (count == null) tr("settings.agentsPanel.counting") else tr("settings.agentsPanel.memoryActive", "count" to count), if ((count ?: 0) > 0) Tone.OK else Tone.NEUTRAL)
            LinkRow(tr("settings.agentsPanel.manageMemory"), { nav.openWeb("/agents/memory") }, web = true)
        }
        state.data(P.CONFINE)?.let { d ->
            Cluster(tr("settings.agentsPanel.fileAccess"), tr("settings.agentsPanel.fileAccessHelp")) {
                ToggleRow(tr("settings.agentsPanel.projectOnly"), d.bool("confine_tool_paths") == true, { n ->
                    vm.flip(P.CONFINE, "confine_tool_paths", n, Msg.of("settings.agents.confineOn"), Msg.of("settings.agents.confineOff"), { e -> Msg.of("settings.toggles.saveFailed", "error" to e, error = true) })
                }, help = tr("settings.agentsPanel.projectOnlyTooltip"))
            }
        }
        Cluster(tr("settings.agentsPanel.mcp"), tr("settings.agentsPanel.mcpHelp")) {
            val refused = state.failed[P.MCP] as? GxError.Refused
            val mcp = state.body(P.MCP)
            when {
                refused != null -> { Pill(tr("settings.agentsPanel.needsKey"), Tone.WARN); Hint(refused.serverMessage); LinkRow(tr("settings.agentsPanel.accessLink"), { vm.openSection(Section.ACCESS) }) }
                mcp == null -> Pill(tr("settings.agentsPanel.checking"), Tone.NEUTRAL)
                else -> {
                    val connected = mcp.int("servers_connected") ?: 0
                    Pill(tr("settings.agentsPanel.mcpConnected", "connected" to connected, "configured" to (mcp.int("servers_configured") ?: 0)), if (connected > 0) Tone.OK else Tone.NEUTRAL)
                    LinkRow(tr("settings.agentsPanel.manageMcp"), { nav.openWeb("/agents/mcp") }, web = true)
                }
            }
        }
        Cluster(tr("settings.agentsPanel.display"), tr("settings.agentsPanel.displayHelp")) {
            if (!ReadRefusal(state, P.DISPLAY, nav)) state.body(P.DISPLAY)?.let { AgentDisplay(it, state, vm) }
                ?: run { if (state.failed[P.DISPLAY] != null) Hint(tr("settingsSections.agentDisplay.probeFailed"), MaterialTheme.colorScheme.error) }
        }
    }
}

@Composable
private fun UncleClaude(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    val k = "settingsAccess.uncleClaude"
    val st = state.data(P.CLAUDE)
    var tested by remember { mutableStateOf<Boolean?>(null) }
    val connectedLabel = tr("$k.connected")
    Cluster("Uncle Claude", tr("$k.help")) {
        if (st == null) {
            state.failed[P.CLAUDE]?.let { Hint(tr("$k.statusReadFailed", "error" to reason(it)), MaterialTheme.colorScheme.error) }
            return@Cluster
        }
        val available = st.bool("available") == true
        Pill(
            when { !available -> tr("$k.notConfigured"); tested == true -> tr("$k.verified"); tested == false -> tr("$k.connectionFailed"); else -> tr("$k.apiKeySet") },
            when { !available -> Tone.WARN; tested == false -> Tone.ERROR; else -> Tone.OK },
        )
        st.str("model")?.let { Hint(it) }
        Act(tr("$k.testConnection"), {
            vm.act("claudeTest", Method.POST, "api/claude/test-connection",
                fail = { tested = false; Msg.raw(reason(it), error = true) },
                ok = { r -> tested = true; Msg.raw(r.payload.str("response") ?: connectedLabel) })
        }, enabled = available, busy = state.isBusy("claudeTest"))
        Hint(tr("$k.testTooltip"))
        SelectRow(tr("$k.escalation"), st.str("escalation_mode") ?: "manual", listOf(
            "manual" to tr("$k.escalationManual"), "smart" to tr("$k.escalationSmart"), "always" to tr("$k.escalationAlways"),
        ), { v ->
            vm.act("claudeConfig", Method.POST, "api/claude/config", body("escalation_mode", v), reload = listOf(P.CLAUDE),
                fail = { Msg.of("$k.escalationFailed", "error" to reason(it), error = true) })
        }, enabled = !state.isBusy("claudeConfig"))
        ToggleRow(tr("$k.scheduledSends"), st.bool("scheduled_sends") == true, { n ->
            vm.act("claudeConfig", Method.POST, "api/claude/config", body("scheduled_sends", n), reload = listOf(P.CLAUDE),
                fail = { Msg.of("$k.scheduledFailed", "error" to reason(it), error = true) })
        }, help = tr("$k.scheduledTooltip"), enabled = available && !state.isBusy("claudeConfig"))
        st.obj("usage")?.let { u ->
            val pct = u.num("budget_used_percent") ?: 0.0
            Hint(tr("$k.usage", "used" to "%,d".format(u.long("total_tokens") ?: 0), "budget" to "%,d".format(u.long("monthly_budget") ?: 0), "percent" to "%.1f".format(pct)))
            LinearProgressIndicator({ (pct / 100).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth())
        }
        Divider()
        Text(tr("$k.selfImprovement"), style = MaterialTheme.typography.titleSmall)
        Hint(tr("$k.selfImprovementHelp"))
        LinkRow(tr("$k.openSelfImprovement"), { nav.openWeb("/self-improvement") }, web = true)
    }
}

@Composable
private fun InboundGuard(g: JsonObject, state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    val k = "settingsAccess.inboundGuard"
    val mode = g.str("mode") ?: "off"
    Cluster(tr("$k.label"), tr("$k.help")) {
        Choices(mode, listOf("off", "observe", "enforce").map { it to tr("$k.modes.$it") }, { v ->
            vm.optimistic(P.INBOUND) { it.withData("mode", v) }
            vm.act("inbound", Method.POST, P.INBOUND, body("mode", v), reload = listOf(P.INBOUND), fail = { Msg.raw(reason(it), error = true) })
        }, enabled = !state.isBusy("inbound"))
        Hint(tr("$k.modes.${mode}Tooltip"))
        val waiting = g.obj("open_by")?.int("waiting") ?: 0
        val open = g.int("open") ?: 0
        Pill(
            when {
                waiting > 0 -> tr("$k.waiting", "count" to waiting)
                open > 0 -> tr("$k.recordedToRead", "count" to open)
                else -> tr("$k.nothingOpen")
            },
            if (waiting > 0) Tone.WARN else Tone.NEUTRAL,
        )
        Actions {
            Act(tr("$k.sweepNow"), {
                vm.act("sweep", Method.POST, "api/settings/inbound_guard/sweep", reload = listOf(P.INBOUND), fail = { Msg.raw(reason(it), error = true) })
            }, enabled = mode != "off", busy = state.isBusy("sweep"))
        }
        Hint(tr("$k.sweepTooltip"))
        LinkRow(tr("$k.reviewFindings"), { nav.openWeb("/settings#settings-agents") }, web = true)
        val git = g.obj("git")
        Hint(if (git?.bool("installed") == true) tr("$k.gitHooksInstalled", "mode" to git.str("mode")) else tr("$k.gitHooksMissing"))
    }
}

@Composable
private fun AgentDisplay(d: JsonObject, state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    val k = "settingsSections.agentDisplay"
    val clipboard = LocalClipboardManager.current
    var showComponents by remember { mutableStateOf(false) }
    val missing = d.strings("missing_apt_packages") + d.strings("missing_pip_packages")
    val running = d.bool("display_running") == true
    Pill(
        when { missing.isNotEmpty() -> tr("$k.pillMissing", "count" to missing.size); running -> tr("$k.pillLive"); else -> tr("$k.pillNotRunning") },
        when { missing.isNotEmpty() -> Tone.WARN; running -> Tone.OK; else -> Tone.NEUTRAL },
    )
    if (missing.isNotEmpty()) Hint(tr("$k.missing", "packages" to missing.joinToString(", ")))
    val busy = state.busy.any { it.startsWith("display") }
    Actions {
        if (missing.isNotEmpty() && d.bool("can_auto_install") == true) {
            Act(tr("$k.installMissing"), {
                vm.say(Msg.of(if (d.str("install_method") == "pkexec") "$k.approvePassword" else "$k.installing"))
                vm.act("displayInstall", Method.POST, "api/agent-control/install-display", reload = listOf(P.DISPLAY),
                    fail = { Msg.of("$k.installFailed", "error" to reason(it), error = true) },
                    ok = { r -> Msg.of(if (r.bool("already_installed") == true) "$k.alreadyInstalled" else "$k.installed") })
            }, busy = state.isBusy("displayInstall"), primary = true)
        }
        if (running) {
            Act(tr("$k.restart"), {
                vm.say(Msg.of("$k.restarting"))
                vm.act("displayStop", Method.POST, "api/agent-control/stop-display", body("force", true),
                    fail = { Msg.of("$k.restartRefused", "error" to reason(it), error = true) },
                    after = {
                        vm.act("displayStart", Method.POST, "api/agent-control/start-display", reload = listOf(P.DISPLAY),
                            fail = { Msg.of("$k.restartFailed", "error" to reason(it), error = true) }, ok = { Msg.of("$k.restarted") })
                    })
            }, enabled = !busy)
            Act(tr("$k.stop"), {
                vm.say(Msg.of("$k.stopping"))
                vm.act("displayStop", Method.POST, "api/agent-control/stop-display", body("force", true), reload = listOf(P.DISPLAY),
                    fail = { Msg.of("$k.stopFailed", "error" to reason(it), error = true) }, ok = { Msg.of("$k.stopped") })
            }, enabled = !busy)
        } else {
            Act(tr("$k.start"), {
                vm.say(Msg.of("$k.starting"))
                vm.act("displayStart", Method.POST, "api/agent-control/start-display", reload = listOf(P.DISPLAY),
                    fail = { Msg.of("$k.startFailed", "error" to reason(it), error = true) }, ok = { Msg.of("$k.started") })
            }, enabled = !busy, primary = true)
        }
        TextButton(onClick = { vm.reload(P.DISPLAY) }) { Text(tr("$k.recheck")) }
        TextButton(onClick = { showComponents = !showComponents }) { Text(if (showComponents) tr("$k.hideComponents") else tr("$k.showComponents")) }
    }
    Hint(if (running) tr("$k.stopTooltip") else tr("$k.startTooltip"))
    if (missing.isNotEmpty() && d.bool("can_auto_install") == true) Hint(if (d.str("install_method") == "pkexec") tr("$k.installTooltipPkexec") else tr("$k.installTooltip"))
    d.str("manual_command")?.takeIf { d.bool("can_auto_install") != true && missing.isNotEmpty() }?.let { cmd ->
        Hint(tr("$k.manualReason"), MaterialTheme.colorScheme.tertiary)
        SelectionContainer { Text(cmd, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall) }
        TextButton(onClick = { clipboard.setText(AnnotatedString(cmd)); vm.say(Msg.of("$k.copied")) }) { Text(tr("$k.copy")) }
    }
    if (showComponents) {
        val labels = mapOf(
            "Xvfb" to "xvfb", "x11vnc" to "x11vnc", "startxfce4" to "xfce", "dbus-run-session" to "dbus", "lsof" to "lsof",
            "xdotool" to "xdotool", "scrot" to "scrot", "browser" to "browser", "mss" to "mss", "display_running" to "displayRunning",
        )
        d.obj("components")?.forEach { (name, v) ->
            val c = v as? JsonObject ?: return@forEach
            val label = labels[name]?.let { tr("$k.components.$it") } ?: name
            val hint = if (c.bool("installed") == true) c.str("version") ?: "" else listOfNotNull(c.str("apt_package")?.let { "apt: $it" }, c.str("pip_package")?.let { "pip: $it" }).joinToString(" · ")
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Pill(label, if (c.bool("installed") == true) Tone.OK else Tone.WARN, Modifier.weight(1f))
                Text(hint, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

// --- Sync --------------------------------------------------------------------------------------

@Composable
fun SyncSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    var confirmApply by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (ReadRefusal(state, P.IC_CONFIG, nav)) return@Column
        val cfg = state.data(P.IC_CONFIG)?.obj("config")
        Cluster(tr("settings.syncPanel.title")) {
            val enabled = cfg?.bool("is_enabled") == true
            val client = cfg?.str("node_mode") == "client"
            val host = cfg?.str("master_url")?.let { runCatching { java.net.URI(it).host }.getOrNull() }
            Pill(
                when { !enabled -> tr("settings.syncPanel.notConnected"); client && host != null -> tr("settings.syncPanel.connectedTo", "host" to host); client -> tr("settings.syncPanel.connectedClient"); else -> tr("settings.syncPanel.connectedMaster") },
                if (enabled) Tone.OK else Tone.NEUTRAL,
            )
            Hint(tr("settings.syncPanel.interconnectorTooltip"))
            if (enabled) {
                val pending = state.data(P.IC_PENDING)?.int("pending_count") ?: 0
                if (pending > 0) { Pill(tr("settings.syncPanel.pending", "count" to pending), Tone.WARN); Hint(tr("settings.syncPanel.pendingTooltip")) }
                val updates = state.data(P.IC_UPDATES)
                val count = updates?.int("count") ?: 0
                if (client && count > 0) {
                    val sum = updates?.obj("summary")
                    Pill(tr("settings.syncPanel.codeUpdates", "count" to count), Tone.WARN)
                    Hint(tr("settings.syncPanel.updatesBreakdown", "backend" to (sum?.int("backend") ?: 0), "frontend" to (sum?.int("frontend") ?: 0), "other" to (sum?.int("other") ?: 0)))
                    Act(tr("settings.syncPanel.apply"), { confirmApply = true }, busy = state.isBusy("icApply"), primary = true)
                    Hint(tr("settings.syncPanel.applyTooltip"))
                }
                Actions {
                    Act(tr("settings.syncPanel.disconnect"), {
                        val full = cfg ?: return@Act
                        vm.act("icToggle", Method.POST, P.IC_CONFIG, JsonObject(full + ("is_enabled" to JsonPrimitive(false))), reload = listOf(P.IC_CONFIG, P.IC_PENDING),
                            fail = { Msg.of("settings.interconnector.notChanged", "error" to reason(it), error = true) },
                            ok = { Msg.of("settings.interconnector.disabled") })
                    }, busy = state.isBusy("icToggle"))
                }
                Hint(tr("settings.syncPanel.disconnectTooltip"))
                LinkRow(tr("settings.syncPanel.manage"), { nav.openWeb("/settings#settings-sync") }, web = true)
            } else {
                LinkRow(tr("settings.syncPanel.connect"), { nav.openWeb("/settings#settings-sync") }, web = true)
                Hint(tr("settings.syncPanel.connectTooltip"))
            }
        }
    }
    if (confirmApply) {
        AlertDialog(
            onDismissRequest = { confirmApply = false },
            text = { Text(tr("settings.interconnector.confirmApply")) },
            confirmButton = {
                TextButton(onClick = {
                    confirmApply = false
                    vm.act("icApply", Method.POST, "api/interconnector/updates/apply", JsonObject(mapOf("files" to JsonArray(emptyList()))), reload = listOf(P.IC_UPDATES),
                        fail = { Msg.of("settings.interconnector.updateFailed", "error" to reason(it), error = true) },
                        ok = { r ->
                            val p = r.payload
                            val args = arrayOf("applied" to (p.int("applied") ?: 0), "created" to (p.int("created") ?: 0), "updated" to (p.int("updated") ?: 0))
                            Msg.of(if (p.bool("restart_required") == true) "settings.interconnector.updatedRestart" else "settings.interconnector.updated", *args)
                        })
                }) { Text(tr("settings.syncPanel.apply")) }
            },
            dismissButton = { TextButton(onClick = { confirmApply = false }) { Text(tr("common.cancel")) } },
        )
    }
}

// --- Access ------------------------------------------------------------------------------------

@Composable
fun AccessSection(state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    val k = "settingsAccess.apiKey"
    val st = state.body(P.AUTH)
    var confirm by remember { mutableStateOf<String?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (st == null) {
            state.failed[P.AUTH]?.let { Hint(tr("$k.statusFailed", "error" to reason(it)), MaterialTheme.colorScheme.error) }
            return@Column
        }
        val machine = st.str("machine") ?: tr("messages.access.defaultMachine")
        val keyRequired = st.bool("key_required") == true
        val (label, tone, text) = when {
            st.bool("network_access") == true && st.bool("on_local_network") == true -> Triple(tr("$k.status.networkAccess"), Tone.OK, tr("$k.status.networkAccessText"))
            // The web text speaks of "this browser"; on the phone the key itself is saved, encrypted.
            st.bool("key_ok") == true || st.bool("session_ok") == true -> Triple(tr("$k.status.signedIn"), Tone.OK, stringResource(R.string.settings_access_signed_in_phone, machine))
            !keyRequired && st.bool("this_machine") == true -> Triple(tr("$k.status.thisMachine"), Tone.OK, tr("$k.status.thisMachineText"))
            keyRequired -> Triple(tr("$k.status.notSignedIn"), Tone.WARN, tr("messages.access.keyRequired", "machine" to machine))
            else -> Triple(tr("$k.status.machineOnly", "machine" to machine), Tone.WARN, if (st.bool("docker") == true) tr("$k.noKeyDocker", "machine" to machine) else tr("$k.noKeyElsewhere", "machine" to machine))
        }
        Cluster(tr("$k.title")) {
            Pill(label, tone)
            Hint(text)
            val protected = st.strings("protected")
            if (protected.isNotEmpty()) Hint(tr("$k.protected", "actions" to protected.joinToString(" · ")))
        }
        Cluster(tr("$k.network"), tr("$k.networkHelp"), note = if (st.bool("network_access") == true) tr("$k.networkNoteOpen") else tr("$k.networkNoteClosed")) {
            val manageable = st.bool("can_manage_network_access") == true
            ToggleRow(tr("$k.networkAccess"), st.bool("network_access") == true, { n ->
                vm.act("network", Method.POST, "api/auth/network-access", body("enabled", n), reload = listOf(P.AUTH), fail = { Msg.raw(reason(it), error = true) })
            }, help = if (manageable) tr("$k.networkTooltip") else st.str("network_access_note") ?: tr("$k.networkChangeElsewhere", "machine" to machine),
                enabled = manageable && !state.isBusy("network"))
            st.str("network_access_note")?.let { Hint(it) }
        }
        Cluster(stringResource(R.string.settings_phone_key)) {
            LinkRow(stringResource(R.string.refusal_add_key), nav.addKey)
        }
        Cluster(tr("$k.thisInstall"), tr("$k.thisInstallHelp"), note = if (keyRequired) tr("$k.hasKey") else tr("$k.noKeyYet")) {
            if (st.bool("can_manage_key") == true) {
                Actions {
                    if (!keyRequired) {
                        Act(tr("$k.create"), {
                            vm.act("key", Method.POST, "api/auth/key", fail = { Msg.raw(reason(it), error = true) }, after = { r -> vm.keyChanged(r.str("key")) })
                        }, busy = state.isBusy("key"), primary = true)
                    } else {
                        Act(tr("$k.replace"), { confirm = "replace" }, busy = state.isBusy("key"))
                        Act(tr("$k.remove"), { confirm = "remove" }, busy = state.isBusy("key"), destructive = true)
                    }
                }
                if (!keyRequired) Hint(tr("$k.createTooltip"))
            } else {
                Hint(st.str("manage_note") ?: if (!keyRequired) (if (st.bool("docker") == true) tr("$k.manageDocker", "machine" to machine) else tr("$k.manageOnMachine", "machine" to machine)) else tr("$k.manageSignIn", "machine" to machine))
            }
        }
    }
    confirm?.let { which ->
        ConfirmActionDialog(
            title = tr(if (which == "replace") "$k.replaceTitle" else "$k.removeTitle"),
            description = tr(if (which == "replace") "$k.replaceDescription" else "$k.removeDescription", "machine" to (st?.str("machine") ?: "")),
            confirmLabel = tr(if (which == "replace") "$k.replace" else "$k.remove"),
            keepsWhole = tr("$k.keeps"),
            onDismiss = { confirm = null },
            onConfirm = {
                confirm = null
                if (which == "replace") vm.act("key", Method.PUT, "api/auth/key", fail = { Msg.raw(reason(it), error = true) }, after = { r -> vm.keyChanged(r.str("key")) })
                else vm.act("key", Method.DELETE, "api/auth/key", fail = { Msg.raw(reason(it), error = true) }, ok = { Msg.of("$k.removedResult") }, after = { vm.keyChanged(null) })
            },
        )
    }
}
