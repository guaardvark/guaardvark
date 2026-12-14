package com.guaardvark.mobile.ui.code

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.NightsStay
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.ArExperimentDto
import com.guaardvark.mobile.net.ArPromotionDto
import com.guaardvark.mobile.net.ArRunDto
import com.guaardvark.mobile.net.ArStatusDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.ui.chat.MarkdownText
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull

@Composable
fun AutoresearchScreen(nav: CodeNav, vm: AutoresearchViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pull.refreshing.collectAsStateWithLifecycle()
    LiveWhileShown(vm::setActive)
    var confirmReset by remember { mutableStateOf(false) }
    var confirmRevert by remember { mutableStateOf(false) }

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("autoresearch"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            state.notice?.let { n -> item { NoticeCard(n, vm::clearNotice) } }
            state.refusal?.let { r -> item { RefusalNotice(r, nav.addKey) } }
            state.statusError?.takeIf { state.status == null }?.let { e ->
                item { if (e is GxError.Refused) RefusalNotice(e, nav.addKey) else NoticeCard(CodeNotice(text = errorText(e), level = CodeNotice.Level.ERROR)) { vm.refresh() } }
            }
            if (state.loading && state.status == null && state.statusError == null) item { LinearProgressIndicator(Modifier.fillMaxWidth()) }
            if (state.codeKeeps.isNotEmpty()) item { CodeKeepsCard(state.codeKeeps) { fix, approve -> vm.decideCodeKeep(fix, approve) } }
            item { RunCard(state, vm) }
            item { SettingsCard(state, vm) { confirmReset = true } }
            item { RunsCard(state, vm) }
            item { PromotionsCard(state.promotions, vm::activatePromotion) { confirmRevert = true } }
            item { ExperimentsCard(state.metrics) }
        }
    }

    state.selectedRun?.let { run -> RunReport(run, state.runLoading, state.savingLedger, onSave = { vm.saveLedger(run) }, onClose = { vm.selectRun(null) }) }

    if (confirmReset) {
        // The page asks with window.confirm and this text, which ends with its own "cannot be undone".
        AlertDialog(
            onDismissRequest = { confirmReset = false },
            text = { Text(tr("autoresearch.settings.resetConfirm")) },
            confirmButton = { TextButton(onClick = { confirmReset = false; vm.resetConfig() }) { Text(tr("autoresearch.settings.reset"), color = MaterialTheme.colorScheme.error) } },
            dismissButton = { TextButton(onClick = { confirmReset = false }) { Text(tr("common.cancel")) } },
        )
    }
    if (confirmRevert) {
        AlertDialog(
            onDismissRequest = { confirmRevert = false },
            title = { Text(tr("autoresearch.revertDialog.title")) },
            text = { Text(tr("autoresearch.revertDialog.body")) },
            confirmButton = { TextButton(onClick = { confirmRevert = false; vm.revertPromotion() }) { Text(tr("autoresearch.revertDialog.confirm"), color = MaterialTheme.colorScheme.tertiary) } },
            dismissButton = { TextButton(onClick = { confirmRevert = false }) { Text(tr("common.cancel")) } },
        )
    }
}

private val RUN_TONE = mapOf("running" to Tone.SUCCESS, "pending" to Tone.INFO, "completed" to Tone.PRIMARY, "halted" to Tone.WARNING, "failed_precondition" to Tone.ERROR, "killed" to Tone.ERROR)

@Composable
private fun arRunStatus(s: String?) = s?.let { trOr("autoresearch.runStatus.$it", it) } ?: "—"

private fun score(v: Double?) = v?.let { "%.3f".format(it) } ?: "—"

@Composable
private fun RunCard(state: AutoresearchUiState, vm: AutoresearchViewModel) {
    val active = state.activeRun
    CodeSection(tr("autoresearch.run.title")) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Icon(Icons.Default.NightsStay, null, tint = MaterialTheme.colorScheme.primary)
            Text(tr("autoresearch.run.intro"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        val modes = listOf("unified" to tr("autoresearch.run.modeUnified"), "rag_tuning" to tr("autoresearch.run.modeRetrieval"), "code_tuning" to tr("autoresearch.run.modeCode"))
        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
            modes.forEachIndexed { i, (id, label) ->
                SegmentedButton(
                    selected = state.mode == id, onClick = { vm.setMode(id) }, enabled = active == null,
                    shape = SegmentedButtonDefaults.itemShape(i, modes.size),
                ) { Text(label, maxLines = 1) }
            }
        }
        OutlinedTextField(
            state.budgetHours, vm::setBudget, Modifier.width(180.dp),
            label = { Text(tr("autoresearch.run.budget")) }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        )
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { vm.researchTonight() }, enabled = !state.starting && active == null, modifier = Modifier.testTag("researchTonight")) {
                if (state.starting) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Icon(Icons.Default.NightsStay, null, Modifier.size(18.dp))
                Spacer(Modifier.size(6.dp)); Text(tr("autoresearch.run.researchTonight"))
            }
            OutlinedButton(onClick = { vm.stop() }, enabled = !state.stopping && active != null) {
                if (state.stopping) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Icon(Icons.Default.Stop, null, Modifier.size(18.dp))
                Spacer(Modifier.size(6.dp)); Text(tr("autoresearch.run.stop"), color = MaterialTheme.colorScheme.tertiary)
            }
        }
        HorizontalDivider()
        Text(tr("autoresearch.evalPairs.summary", "pairs" to evalPairsText(state.status)), style = MaterialTheme.typography.bodyMedium)
        OutlinedButton(onClick = { vm.regeneratePairs() }, enabled = !state.regenerating && active == null) {
            Text(if (state.regenerating) tr("autoresearch.evalPairs.regenerating") else tr("autoresearch.evalPairs.regenerate"))
        }
        if (active != null) {
            HorizontalDivider()
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Pill(arRunStatus(active.status), RUN_TONE[active.status] ?: Tone.NEUTRAL)
                Text(
                    tr("autoresearch.run.progress", "tag" to active.runTag.orEmpty(), "count" to (active.experimentsCompleted ?: 0)) +
                        (state.status?.currentParameter?.let { " · $it" } ?: ""),
                    style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f),
                )
            }
            val points = state.metrics.filter { active.runTag == null || it.runTag == active.runTag }.mapNotNull { it.compositeScore }.reversed()
            Sparkline(points)
            val remaining = state.status?.activeRun?.budgetRemainingS
            val budget = active.wallClockBudgetS
            if (remaining != null && budget != null && budget > 0) {
                LinearProgressIndicator(progress = { ((1 - remaining / budget).coerceIn(0.0, 1.0)).toFloat() }, modifier = Modifier.fillMaxWidth())
                Text(tr("autoresearch.run.minutesRemaining", "minutes" to kotlin.math.ceil(remaining / 60).toInt()), style = MaterialTheme.typography.bodySmall)
            } else {
                LinearProgressIndicator(Modifier.fillMaxWidth())
            }
        }
    }
}

/** ScoreSparkline: the run's composite scores as one line, shown from two points. */
@Composable
private fun Sparkline(points: List<Double>) {
    if (points.size < 2) return
    val color = MaterialTheme.colorScheme.primary
    val label = tr("autoresearch.sparkline")
    Canvas(Modifier.width(160.dp).height(28.dp).testTag("sparkline").semantics { contentDescription = label }) {
        val min = points.min(); val max = points.max(); val span = (max - min).takeIf { it != 0.0 } ?: 1.0
        val path = Path()
        points.forEachIndexed { i, v ->
            val x = i / (points.size - 1f) * size.width
            val y = size.height - 2f - ((v - min) / span).toFloat() * (size.height - 4f)
            if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
        }
        drawPath(path, color, style = Stroke(width = 1.5.dp.toPx()))
        drawCircle(color, 2.dp.toPx(), Offset(size.width, size.height - 2f - ((points.last() - min) / span).toFloat() * (size.height - 4f)))
    }
}

@Composable
private fun SettingsCard(state: AutoresearchUiState, vm: AutoresearchViewModel, onReset: () -> Unit) {
    val autoStartName = tr("autoresearch.settings.autoStartName")
    CodeSection(tr("autoresearch.settings.title"), help = tr("autoresearch.settings.intro")) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(tr("autoresearch.settings.autoStart"), Modifier.weight(1f))
            if ("rag_autoresearch_auto_enabled" in state.savedKeys) SavedMark()
            Switch(
                checked = state.settings["rag_autoresearch_auto_enabled"] == "true",
                onCheckedChange = { vm.saveSetting("rag_autoresearch_auto_enabled", it.toString(), autoStartName) },
                enabled = !state.resetting, modifier = Modifier.testTag("autoStart"),
            )
        }
        val judgeWarning = judgeWarning(state.status)
        listOf(
            Triple("autoresearch_proposer_model", "proposerModel", tr("autoresearch.settings.activeModelPlaceholder")),
            Triple("autoresearch_judge_model", "judgeModel", tr("autoresearch.settings.activeModelPlaceholder")),
            Triple("autoresearch_nightly_window", "nightlyWindow", "01:00-06:00"),
        ).forEach { (key, label, placeholder) ->
            val name = tr("autoresearch.settings.${label}Name")
            SettingField(
                stored = state.settings[key].orEmpty(), label = tr("autoresearch.settings.$label"), placeholder = placeholder,
                enabled = !state.resetting, saved = key in state.savedKeys,
                warning = if (key == "autoresearch_judge_model") judgeWarning else null,
            ) { v -> vm.saveSetting(key, v, name) }
        }
        HorizontalDivider()
        Text(tr("autoresearch.settings.resetNote"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        OutlinedButton(onClick = onReset, enabled = !state.resetting) {
            if (state.resetting) { CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp); Spacer(Modifier.size(6.dp)) }
            Text(tr("autoresearch.settings.reset"), color = MaterialTheme.colorScheme.error)
        }
    }
}

@Composable
private fun SavedMark() {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Default.Check, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.primary)
        Text(tr("autoresearch.settings.saved"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
    }
}

/** A field that saves when it loses focus or on Done, and goes back to the stored value when a save is refused. */
@Composable
private fun SettingField(stored: String, label: String, placeholder: String, enabled: Boolean, saved: Boolean, warning: String?, onCommit: (String) -> Unit) {
    var draft by rememberSaveable(stored) { mutableStateOf(stored) }
    var focused by remember { mutableStateOf(false) }
    val focus = LocalFocusManager.current
    OutlinedTextField(
        draft, { draft = it },
        Modifier.fillMaxWidth().onFocusChanged { f -> if (focused && !f.isFocused && draft != stored) onCommit(draft); focused = f.isFocused },
        label = { Text(label) }, placeholder = { Text(placeholder) }, singleLine = true, enabled = enabled,
        supportingText = when {
            saved -> ({ Text(tr("autoresearch.settings.saved"), color = MaterialTheme.colorScheme.primary) })
            warning != null -> ({ Text(warning, color = MaterialTheme.colorScheme.tertiary) })
            else -> null
        },
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { focus.clearFocus() }),
    )
}

@Composable
private fun RunsCard(state: AutoresearchUiState, vm: AutoresearchViewModel) {
    CodeSection(tr("autoresearch.runs.title")) {
        if (state.runs.isEmpty()) EmptyLine(tr("autoresearch.runs.empty"))
        state.runs.forEach { run ->
            val outcome = runOutcome(run)
            Column(Modifier.fillMaxWidth().clickable { vm.selectRun(run.id) }.padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(run.runTag ?: run.id, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Pill(arRunStatus(run.status), RUN_TONE[run.status] ?: Tone.NEUTRAL)
                }
                Text(
                    listOfNotNull(run.mode, serverTime(run.startedAt) + " → " + serverTime(run.endedAt)).joinToString(" · "),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    tr("autoresearch.runs.experiments") + ": " + (run.experimentsCompleted ?: 0) + (run.experimentsPlanned?.let { " / $it" } ?: "") +
                        " · " + tr("autoresearch.runs.scores") + ": " + outcome,
                    style = MaterialTheme.typography.bodySmall,
                )
                run.haltReason?.let { Text(tr("autoresearch.runs.haltReason") + ": " + it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                HorizontalDivider()
            }
        }
    }
}

@Composable
private fun RunReport(run: ArRunDto, loading: Boolean, saving: Boolean, onSave: () -> Unit, onClose: () -> Unit) {
    FullScreenPanel(
        title = tr("autoresearch.runs.reportHeading", "tag" to (run.runTag ?: run.id)),
        onClose = onClose,
        actions = {
            TextButton(onClick = onSave, enabled = !saving, modifier = Modifier.testTag("saveLedger")) {
                Icon(Icons.Default.Download, null, Modifier.size(16.dp)); Spacer(Modifier.size(4.dp)); Text("TSV")
            }
        },
    ) {
        if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
        Column(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(tr("autoresearch.runs.ledgerTooltip"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            val md = run.reportMd
            // The report quotes model-proposed values; MarkdownText draws text only and loads nothing remote.
            if (!md.isNullOrBlank()) MarkdownText(md, MaterialTheme.colorScheme.onSurface)
            else if (!loading) Text(tr("autoresearch.runs.noReport"), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun PromotionsCard(promotions: List<ArPromotionDto>, onActivate: (ArPromotionDto) -> Unit, onRevert: () -> Unit) {
    CodeSection(tr("autoresearch.promotions.title"), trailing = {
        TextButton(onClick = onRevert) { Text(tr("autoresearch.promotions.revert"), color = MaterialTheme.colorScheme.tertiary) }
    }) {
        if (promotions.isEmpty()) EmptyLine(tr("autoresearch.promotions.empty"))
        promotions.forEach { p ->
            var open by remember { mutableStateOf(false) }
            Column(Modifier.fillMaxWidth().clickable { open = !open }.padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(serverTime(p.createdAt), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                    Pill(if (p.status == "promoted") tr("autoresearch.promotions.promoted") else p.status ?: "—", if (p.status == "promoted") Tone.PRIMARY else Tone.NEUTRAL)
                    if (p.isActive) Pill(tr("autoresearch.promotions.activeChip"), Tone.SUCCESS)
                }
                Text(
                    tr("autoresearch.promotions.source") + ": " + (p.source ?: "—") + " · " + tr("autoresearch.promotions.score") + ": " + score(p.compositeScore),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                val params = p.params
                if (params != null) {
                    if (open) MonoBlock(pretty(params), maxHeight = 200.dp)
                    else Text(params.toString(), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                if (!p.isActive) TextButton(onClick = { onActivate(p) }) { Text(tr("autoresearch.promotions.activate")) }
                HorizontalDivider()
            }
        }
    }
}

@Composable
private fun ExperimentsCard(metrics: List<ArExperimentDto>) {
    CodeSection(tr("autoresearch.experiments.title")) {
        if (metrics.isEmpty()) EmptyLine(tr("autoresearch.experiments.empty"))
        metrics.forEach { exp ->
            val label = experimentLabel(exp)
            var open by remember { mutableStateOf(false) }
            Column(Modifier.fillMaxWidth().clickable { open = !open }.padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(
                        "${exp.parameter.orEmpty()} → ${(exp.newValue as? JsonPrimitive)?.contentOrNull ?: exp.newValue?.toString().orEmpty()}",
                        Modifier.weight(1f), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, maxLines = if (open) 4 else 1, overflow = TextOverflow.Ellipsis,
                    )
                    Pill(label.status, label.tone)
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(serverTime(exp.createdAt), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    exp.delta?.takeIf { label.kind != "health" }?.let { d -> Text((if (d > 0) "+" else "") + "%.3f".format(d), style = MaterialTheme.typography.bodySmall) }
                    if (exp.proposalSource != null) Pill(label.source, if (exp.proposalSource == "llm") Tone.INFO else if (label.selfReported) Tone.WARNING else Tone.NEUTRAL, outlined = exp.proposalSource != "llm")
                }
                if (open) {
                    exp.hypothesis?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                    if (label.selfReported) Text(tr("autoresearch.experiments.selfReported"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                    val m = exp.retrievalMetrics
                    fun metric(k: String) = (m?.get(k) as? JsonPrimitive)?.doubleOrNull
                    Text(
                        tr("autoresearch.experiments.judge") + ": " + (exp.judgeModel ?: "—") + " · " + tr("autoresearch.experiments.hitRate") + " " + score(metric("hit_rate_at_k")) +
                            " · MRR " + score(metric("mrr")) + " · nDCG " + score(metric("ndcg_at_10")),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                HorizontalDivider()
            }
        }
    }
}

// ---- utils/autoresearchLabels.js ----

private val REASON_KEYS = mapOf(
    "ollama_unreachable" to "ollamaUnreachable", "insufficient_corpus" to "insufficientCorpus", "no_eval_pairs" to "noEvalPairs",
    "eval_sources_not_indexed" to "evalSourcesNotIndexed", "judge_unset" to "judgeUnset", "judge_same_as_answer_model" to "judgeSameAsAnswerModel",
    "celery_unreachable" to "celeryUnreachable", "baseline_eval_failed" to "baselineEvalFailed", "prerequisite_check_failed" to "prerequisiteCheckFailed",
    "codebase_locked" to "codebaseLocked", "self_improvement_disabled" to "selfImprovementDisabled",
)

/** A run's halt reason in plain words; several arrive joined by "; ", an unknown code shows as the backend wrote it. */
@Composable
fun describeReasons(halt: String?): String {
    val parts = halt.orEmpty().split("; ").map { it.trim() }.filter { it.isNotEmpty() }
    if (parts.isEmpty()) return tr("messages.autoresearch.noReason")
    val known = REASON_KEYS.mapValues { (_, k) -> tr("messages.autoresearch.reasons.$k") }
    return parts.joinToString("; ") { p -> Regex("^[a-z_]+").find(p)?.value?.let { known[it] } ?: p }
}

@Composable
private fun runOutcome(run: ArRunDto): String {
    if (run.status == "failed_precondition") return tr("messages.autoresearch.notRun", "reasons" to describeReasons(run.haltReason))
    val base = run.baselineScore; val latest = run.latestScore; val best = run.bestTriedScore
    if (base == null && latest == null) return if (run.status == "pending") tr("messages.autoresearch.starting") else tr("messages.autoresearch.noBaseline")
    return if (best != null) tr("messages.autoresearch.scoresWithBest", "base" to score(base), "latest" to score(latest), "best" to score(best))
    else "${score(base)} → ${score(latest)}"
}

@Composable
private fun evalPairsText(status: ArStatusDto?): String {
    val pairs = status?.evalPairs ?: return "—"
    if (pairs.active == 0) return tr("messages.autoresearch.evalPairsNone")
    return if (pairs.notIndexed > 0) tr("messages.autoresearch.evalPairsWithUnindexed", "active" to pairs.active, "unindexed" to pairs.notIndexed)
    else tr("messages.autoresearch.evalPairsActive", "active" to pairs.active)
}

@Composable
private fun judgeWarning(status: ArStatusDto?): String? {
    val judge = status?.judge ?: return null
    if (judge.independent != false) return null
    val model = judge.answerModel ?: tr("messages.autoresearch.activeChatModel")
    return if (judge.problem == "judge_same_as_answer_model") tr("messages.autoresearch.judgeIsAnswerModel", "model" to model)
    else tr("messages.autoresearch.judgeNotSet", "model" to model)
}

private data class ExpLabel(val kind: String, val status: String, val source: String, val tone: Tone, val selfReported: Boolean)

@Composable
private fun experimentLabel(exp: ArExperimentDto): ExpLabel {
    if (exp.proposalSource == "heal") {
        val outcome = when (exp.status) { "keep" -> "pass"; "discard" -> "fail"; null -> "unknown"; else -> exp.status }
        val shown = when (outcome) {
            "pass" -> tr("messages.autoresearch.healthPass")
            "fail" -> tr("messages.autoresearch.healthFail")
            "unknown" -> tr("messages.autoresearch.healthUnknown")
            else -> outcome
        }
        return ExpLabel("health", tr("messages.autoresearch.healthStatus", "outcome" to shown), tr("messages.autoresearch.healthCheck"), if (outcome == "fail") Tone.WARNING else Tone.NEUTRAL, false)
    }
    val selfReported = (exp.retrievalMetrics?.get("self_reported") as? JsonPrimitive)?.contentOrNull.let { it != null && it != "false" && it != "0" } || exp.proposalSource == "code_arm"
    val status = exp.status ?: "—"
    return ExpLabel(
        if (selfReported) "self_reported" else "experiment", status,
        if (selfReported) tr("messages.autoresearch.selfReported") else exp.proposalSource ?: "—",
        when (status) { "keep" -> Tone.SUCCESS; "crash" -> Tone.ERROR; else -> Tone.NEUTRAL }, selfReported,
    )
}
