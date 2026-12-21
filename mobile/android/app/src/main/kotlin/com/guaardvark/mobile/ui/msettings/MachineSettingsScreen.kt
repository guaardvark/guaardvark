package com.guaardvark.mobile.ui.msettings

import kotlinx.coroutines.delay
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.foundation.layout.Box
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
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
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SecureScreen
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.library.Msg
import com.guaardvark.mobile.ui.library.msgText

/** Where the Settings screen hands off: native screens, the machine's details, and the web UI. */
data class SettingsNav(
    val openWeb: (String) -> Unit,
    val addKey: () -> Unit,
    val openAppSettings: () -> Unit,
    val openVoice: () -> Unit,
    val openStatus: () -> Unit,
    val openDashboard: () -> Unit,
    val openPlugins: () -> Unit,
)

@Composable
fun MachineSettingsScreen(nav: SettingsNav, vm: MachineSettingsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val owner = LocalLifecycleOwner.current
    // Reads and timers run only while the screen shows, as the page's do while it is mounted.
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setLive(true)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setLive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setLive(true)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setLive(false) }
    }
    val open = state.open
    BackHandler(enabled = open != null) { vm.openSection(null) }

    Column(Modifier.fillMaxSize().testTag("machineSettings")) {
        if (open != null) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { vm.openSection(null) }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, tr("settings.pageTitle")) }
                Text(tr(open.titleKey), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            }
        }
        // The notice floats over the list rather than heading it: a row inserted at the top moved
        // every switch down under the finger right after a tap, so a second tap hit another row.
        Box(Modifier.weight(1f)) {
        RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                state.refused?.let { e -> item { RefusalNotice(e, nav.addKey) } }
                if (open == null) {
                    item { Strip(state, vm) }
                    items(Section.entries.toList(), key = { it.name }) { s -> SectionRow(s, state) { vm.openSection(s) } }
                } else {
                    open.helpKey?.let { k -> item { Text(tr(k), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) } }
                    sectionContent(open, state, vm, nav)
                }
            }
        }
        state.notice?.let { n ->
            // A confirmation clears itself; an error stays until dismissed.
            if (!n.error) LaunchedEffect(n) { delay(4_000); vm.clearNotice() }
            Box(Modifier.align(Alignment.BottomCenter).padding(12.dp)) { NoticeCard(n, vm::clearNotice) }
        }
        }
    }

    state.newKey?.let { key -> NewKeyDialog(key, vm::dismissNewKey) }
    state.restart?.let { phase -> RestartDialog(phase, state.restartAttempt, vm::dismissRestart) }
}

private fun LazyListScope.sectionContent(s: Section, state: MachineSettingsUi, vm: MachineSettingsViewModel, nav: SettingsNav) {
    // A route this section could not read says why once, at the top, unless it is a refusal (shown above).
    val failures = s.reads.mapNotNull { state.failed[it] }.filter { it !is GxError.Refused }.distinctBy { it::class }
    if (failures.isNotEmpty() && s.reads.none { it in state.res }) {
        item { Text(errorText(failures.first()), color = MaterialTheme.colorScheme.error) }
    } else if (s.reads.any { it in state.loading } && s.reads.none { it in state.res }) {
        item { Row(verticalAlignment = Alignment.CenterVertically) { CircularProgressIndicator(Modifier.size(20.dp)); Text(tr("common.loading"), Modifier.padding(start = 8.dp)) } }
    }
    when (s) {
        Section.GENERAL -> item { GeneralSection(state, vm, nav) }
        Section.MODELS -> item { ModelsSection(state, vm, nav) }
        Section.CHAT -> item { ChatSection(state, vm, nav) }
        Section.GENERATION -> item { GenerationSection(state, vm, nav) }
        Section.KNOWLEDGE -> item { KnowledgeSection(state, vm, nav) }
        Section.AGENTS -> item { AgentsSection(state, vm, nav) }
        Section.SYNC -> item { SyncSection(state, vm, nav) }
        Section.ACCESS -> item { AccessSection(state, vm, nav) }
        Section.DATA -> item { DataSection(state, vm, nav) }
        Section.DANGER -> item { DangerSection(state, vm, nav) }
        Section.DEVELOPER -> item { DeveloperSection(state, vm, nav) }
        Section.ABOUT -> item { AboutSection(state) }
    }
}

@Composable
fun noticeText(n: Msg): String = when (n.key) {
    MachineSettingsViewModel.RULES_SUMMARY -> {
        val r = n.args["r"] as kotlinx.serialization.json.JsonObject
        buildString {
            append(r.str("message") ?: tr("settings.rules.importCompleted"))
            append(" " + tr("settings.rules.created", "count" to (r.int("created") ?: 0)))
            append(" " + tr("settings.rules.updated", "count" to (r.int("updated") ?: 0)))
            append(" " + tr("settings.rules.skipped", "count" to (r.int("skipped") ?: 0)))
            val errs = (r["errors"] as? kotlinx.serialization.json.JsonArray).orEmpty().map { it.toString().trim('"') }
            if (errs.isNotEmpty()) append(" " + tr("settings.rules.details", "details" to errs.joinToString("; ")))
        }
    }
    MachineSettingsViewModel.SAVED_KEY -> stringResource(R.string.saved_to, n.args["name"].toString(), com.guaardvark.mobile.data.SaveFolder.DOWNLOADS.shown)
    JOINED -> (n.args["parts"] as List<*>).filterIsInstance<Msg>().map { nestedText(it) }.joinToString(" ")
    else -> nestedText(n)
}

/** A message whose arguments may be messages or lists of them (the embedding switch's "not rebuilt" items). */
@Composable
private fun nestedText(m: Msg): String {
    m.raw?.let { return it }
    if (m.args.values.none { it is Msg || it is List<*> || it is SizeArg || it is DetailsArg }) return msgText(m)
    val args = m.args.mapValues { (_, v) ->
        when (v) {
            is Msg -> nestedText(v)
            is SizeArg -> sizeText(v.bytes)
            is DetailsArg -> v.parts.map { nestedText(it) }.joinToString(", ")
            is List<*> -> v.filterIsInstance<Msg>().map { nestedText(it) }.joinToString("; ")
            else -> v
        }
    }
    return msgText(m.copy(args = args))
}

@Composable
private fun NoticeCard(n: Msg, onDismiss: () -> Unit) {
    Card(Modifier.fillMaxWidth().testTag("settingsNotice"), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHighest), elevation = CardDefaults.cardElevation(defaultElevation = 6.dp)) {
        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(noticeText(n), Modifier.weight(1f).padding(vertical = 8.dp), color = if (n.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

/** One line under each section's name on the list: what it holds now, where that is known. */
@Composable
private fun SectionRow(s: Section, state: MachineSettingsUi, onClick: () -> Unit) {
    Card(Modifier.fillMaxWidth().clickable(onClick = onClick).testTag("section-${s.name.lowercase()}")) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(tr(s.titleKey), style = MaterialTheme.typography.titleMedium, color = if (s == Section.DANGER) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                s.helpKey?.let { Text(tr(it), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis) }
            }
            Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** DashboardStrip: the tiles over the panels, one per line on a phone. */
@Composable
private fun Strip(state: MachineSettingsUi, vm: MachineSettingsViewModel) {
    Card(Modifier.fillMaxWidth().testTag("settingsStrip"), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            state.data(P.VERSION)?.str("version")?.let { Text("v$it", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            val active = state.data(P.MODEL)?.str("model")?.takeIf { it.isNotBlank() }
            Tile(tr("settings.strip.chatModel"), active ?: tr("settings.strip.none"), if (active != null) Tone.OK else Tone.NEUTRAL) { vm.openSection(Section.MODELS) }
            val embedding = state.body(P.INDEX_INFO)?.str("embedding_model")
            val embedValue = when {
                state.failed[P.INDEX_INFO] != null -> tr("settings.strip.notAvailable")
                state.body(P.INDEX_INFO) == null -> null
                embedding.isNullOrBlank() -> tr("settings.strip.notSet")
                else -> embedding
            }
            val dims = state.data(P.EMBED_LIST)?.objs("models")?.firstOrNull { it.str("name") == embedding }?.int("dimensions")
            embedValue?.let { Tile(tr("settings.strip.embedding"), it + (dims?.let { d -> " · ${d}d" } ?: ""), if (embedding.isNullOrBlank()) Tone.NEUTRAL else Tone.OK) }
            val res = state.body(P.RESOURCES)?.takeIf { it.bool("success") == true }?.let { it.payload }
            res?.obj("gpu")?.let { g ->
                val total = g.num("total_mb") ?: 0.0
                if (total > 0) {
                    Tile(tr("settings.strip.vram"), tr("settings.strip.vramValue", "used" to "%.1f".format((g.num("used_mb") ?: 0.0) / 1024), "total" to "%.1f".format(total / 1024)), Tone.OK)
                    g.num("utilization_pct")?.let { LinearProgressIndicator({ (it / 100).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth()) }
                }
            }
            res?.let { r ->
                val loaded = r.objs("loaded_models").mapNotNull { it.str("name") }
                Tile(tr("settings.strip.loaded"), if (loaded.isEmpty()) tr("settings.strip.nothing") else tr("settings.strip.modelsLoaded", "count" to loaded.size) + " · " + loaded.joinToString(", "), if (loaded.isEmpty()) Tone.NEUTRAL else Tone.OK)
                // "nothing" beside a nearly full card needs its reason: this row counts chat models only.
                if (loaded.isEmpty()) Hint(tr("settings.strip.loadedHelp"))
            }
            val profiles = state.data(P.PROFILES)?.objs("profiles").orEmpty()
            if (profiles.isNotEmpty()) {
                val rows = profiles.sumOf { it.obj("projection")?.long("rows") ?: 0L }
                val bytes = profiles.sumOf { it.obj("projection")?.long("size_bytes") ?: 0L }
                val paused = state.body(P.PAUSED)?.bool("paused") == true
                val sub = tr("settings.strip.profilesActive", "active" to profiles.count { it.bool("active") == true }, "total" to profiles.size) + if (paused) " · " + tr("settings.strip.paused") else ""
                Tile(tr("settings.strip.index"), (if (rows > 0) tr("settings.strip.indexValue", "rows" to "%,d".format(rows), "size" to sizeText(bytes)) else tr("settings.strip.empty")) + " · " + sub, if (rows > 0) Tone.OK else Tone.NEUTRAL) { vm.openSection(Section.KNOWLEDGE) }
            }
            val img = state.body(P.IMAGE_STATUS)
            val imgData = img?.takeIf { it.bool("success") == true }?.obj("data")
            val available = imgData?.bool("service_available") == true && imgData.bool("image_generator_available") == true
            Tile(
                tr("settings.strip.imageGeneration"),
                when { img == null && state.failed[P.IMAGE_STATUS] == null -> tr("settings.strip.checking"); available -> tr("settings.strip.available"); else -> tr("settings.strip.unavailable") },
                when { img == null && state.failed[P.IMAGE_STATUS] == null -> Tone.WARN; available -> Tone.OK; else -> Tone.NEUTRAL },
            )
            val ic = state.data(P.IC_CONFIG)?.obj("config")
            if (ic?.bool("is_enabled") == true) {
                val pending = state.data(P.IC_PENDING)?.int("pending_count") ?: 0
                val updates = state.data(P.IC_UPDATES)?.int("count") ?: 0
                Tile(
                    tr("settings.strip.interconnector"),
                    when { updates > 0 -> tr("settings.strip.codeUpdates", "count" to updates); pending > 0 -> tr("settings.strip.pending", "count" to pending); else -> tr("settings.strip.inSync") },
                    if (pending > 0 || updates > 0) Tone.WARN else Tone.OK,
                ) { vm.openSection(Section.SYNC) }
            }
        }
    }
}

@Composable
private fun Tile(label: String, value: String, tone: Tone, onClick: (() -> Unit)? = null) {
    Row(
        Modifier.fillMaxWidth().then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier).padding(vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(label, Modifier.weight(0.4f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value, Modifier.weight(0.6f), style = MaterialTheme.typography.bodyMedium, color = if (tone == Tone.WARN) toneColor(tone) else MaterialTheme.colorScheme.onSurface)
    }
}

/** The new-key dialog: shown once; the phone already keeps the key for this machine. */
@Composable
private fun NewKeyDialog(key: String, onDone: () -> Unit) {
    SecureScreen()
    val clipboard = LocalClipboardManager.current
    AlertDialog(
        onDismissRequest = {},
        title = { Text(tr("settingsAccess.apiKey.newKey.title")) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.settings_new_key_body), style = MaterialTheme.typography.bodyMedium)
                SelectionContainer { Text(key, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodyMedium) }
                TextButton(onClick = { clipboard.setText(AnnotatedString(key)) }) { Text(tr("settingsAccess.apiKey.newKey.copy")) }
                Text(tr("settingsAccess.apiKey.newKey.lostIt"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        confirmButton = { TextButton(onClick = onDone) { Text(tr("settingsAccess.apiKey.newKey.done")) } },
    )
}

@Composable
private fun RestartDialog(phase: RestartPhase, attempt: Int, onClose: () -> Unit) {
    AlertDialog(
        onDismissRequest = { if (phase == RestartPhase.BACK || phase == RestartPhase.FAILED) onClose() },
        title = { Text(tr("backups.reboot.title")) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                when (phase) {
                    RestartPhase.STARTING -> { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(tr("backups.reboot.initiating")) }
                    RestartPhase.WAITING -> {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                        Text(tr("backups.reboot.waitingForOnline"))
                        if (attempt > 0 && attempt % 5 == 0) Text(tr("backups.reboot.waitingAttempt", "attempt" to attempt, "max" to 60), style = MaterialTheme.typography.bodySmall)
                    }
                    RestartPhase.BACK -> Text(tr("backups.reboot.backOnline"))
                    RestartPhase.FAILED -> Text(tr("backups.reboot.didNotComeBack"), color = MaterialTheme.colorScheme.error)
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onClose, enabled = phase == RestartPhase.BACK || phase == RestartPhase.FAILED) {
                Text(if (phase == RestartPhase.STARTING || phase == RestartPhase.WAITING) tr("backups.reboot.rebooting") else tr("dialogs.shared.close"))
            }
        },
    )
}
