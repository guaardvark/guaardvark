package com.guaardvark.mobile.ui.agents

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.AgentDto
import com.guaardvark.mobile.net.AgentGroups
import com.guaardvark.mobile.net.AgentTest
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.library.Msg
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

private val PrettyJson = Json { prettyPrint = true }

@Composable
private fun toneColor(tone: String): Color = when (tone) {
    "ok" -> Color(0xFF4CAF50)
    "warn" -> Color(0xFFFF9800)
    else -> MaterialTheme.colorScheme.outline
}

/** agentSub: why it cannot run, or its tool count, limit, model and edits. */
@Composable
private fun agentSub(a: AgentDto): String {
    if (!a.enabled) return tr("agents.tile.off")
    a.unavailableReason?.let { return it }
    if (a.isOrchestrator) return tr("agents.tile.handsSteps")
    val parts = mutableListOf(tr("agents.tile.toolCount", "count" to a.tools.size))
    if (a.toolsMissing.isNotEmpty()) parts += tr("agents.tile.missingCount", "count" to a.toolsMissing.size)
    parts += tr("agents.tile.maxSteps", "max" to a.maxIterations)
    a.model?.let { parts += it }
    if (a.edits.isNotEmpty()) parts += tr("agents.tile.edited")
    return parts.joinToString(" · ")
}

@Composable
private fun fieldLabel(field: String) = when (field) {
    "system_prompt" -> tr("agents.edit.instructions")
    "max_iterations" -> tr("agents.edit.maxIterations")
    "model" -> tr("agents.edit.model")
    else -> field
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AgentsScreen(onAddKey: (String) -> Unit, vm: AgentsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.start() }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }
    val clipboard = LocalClipboardManager.current
    var menuFor by remember { mutableStateOf<AgentDto?>(null) }
    val groups = AgentGroups.group(state.agents)

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("agents"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            state.error?.let { e -> item { LoadError(e, addKey) { vm.refresh() } } }
            state.notice?.let { n -> item { NoticeBar(n, vm::dismissNotice) } }
            state.actionError?.let { e -> item { ActionError(e, addKey, vm::dismissActionError) } }
            when {
                state.loading && state.agents.isEmpty() -> item { CenterLoading() }
                state.agents.isEmpty() && state.error == null -> item {
                    EmptyCard(tr("agents.page.emptyTitle"), hint = tr("agents.page.emptyDescription"))
                }
                else -> groups.forEach { (key, agents) ->
                    item(key = "group-$key") {
                        Column(Modifier.padding(top = 6.dp)) {
                            Text(tr("agents.groups.$key"), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
                            if (key != "other") {
                                Text(tr("agents.groups.${key}Help"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                    items(agents, key = { it.id }) { a -> AgentCard(a, { vm.openEdit(a) }, { menuFor = a }) }
                }
            }
        }
    }

    menuFor?.let { a ->
        ModalBottomSheet(onDismissRequest = { menuFor = null }) {
            Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 12.dp)) {
                Text(a.name, Modifier.padding(horizontal = 20.dp, vertical = 8.dp), style = MaterialTheme.typography.titleMedium)
                HorizontalDivider()
                MenuRow(tr("agents.actions.edit")) { menuFor = null; vm.openEdit(a) }
                MenuRow(tr("agents.actions.test")) { menuFor = null; vm.openTest(a) }
                MenuRow(if (a.enabled) tr("agents.actions.disable") else tr("agents.actions.enable")) { menuFor = null; vm.toggle(a) }
                MenuRow(tr("agents.actions.copyId")) {
                    menuFor = null
                    clipboard.setText(AnnotatedString(a.id))
                    vm.notify(Msg.of("agents.page.copied", "id" to a.id))
                }
                MenuRow(tr("agents.actions.resetToDefault"), enabled = a.edits.isNotEmpty(), danger = true) { menuFor = null; vm.askReset(a) }
            }
        }
    }

    state.editing?.let { a -> AgentEditSheet(a, state, vm) }
    state.test?.let { t -> AgentTestSheet(t, vm) }
    state.resetTarget?.let { a ->
        ConfirmActionDialog(
            title = tr("agents.reset.title", "name" to a.name.ifBlank { tr("agents.reset.unnamedAgent") }),
            description = tr("agents.reset.description"),
            facts = a.edits.map { fieldLabel(it) to tr("agents.reset.backToDefault") },
            keeps = tr("agents.reset.keeps"),
            confirmLabel = tr("agents.reset.confirm"),
            busy = state.resetting,
            onConfirm = vm::confirmReset,
            onDismiss = { vm.askReset(null) },
        )
    }
}

@Composable
fun MenuRow(label: String, enabled: Boolean = true, danger: Boolean = false, onClick: () -> Unit) {
    Text(
        label,
        Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = onClick).padding(horizontal = 20.dp, vertical = 14.dp),
        color = when {
            !enabled -> MaterialTheme.colorScheme.onSurface.copy(alpha = 0.38f)
            danger -> MaterialTheme.colorScheme.error
            else -> MaterialTheme.colorScheme.onSurface
        },
        style = MaterialTheme.typography.bodyLarge,
    )
}

@Composable
private fun AgentCard(a: AgentDto, onOpen: () -> Unit, onMenu: () -> Unit) {
    Card(Modifier.fillMaxWidth().clickable(onClick = onOpen).testTag("agent-${a.id}")) {
        Row(Modifier.padding(start = 14.dp, top = 10.dp, bottom = 10.dp), verticalAlignment = Alignment.Top) {
            Box(Modifier.padding(top = 7.dp).size(9.dp).background(toneColor(a.tone), CircleShape))
            Column(Modifier.weight(1f).padding(start = 10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(a.name, style = MaterialTheme.typography.titleSmall)
                Text(
                    a.summary?.takeIf { it.isNotBlank() } ?: a.description,
                    style = MaterialTheme.typography.bodyMedium, maxLines = 3, overflow = TextOverflow.Ellipsis,
                )
                Text(
                    agentSub(a), style = MaterialTheme.typography.bodySmall,
                    color = if (a.tone == "warn") toneColor("warn") else MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            IconButton(onClick = onMenu) { Icon(Icons.Default.MoreVert, tr("agents.actions.edit")) }
        }
    }
}

/** AgentEditDialog: on/off at once, the rest on Save; only the fields the agent lists as editable. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AgentEditSheet(a: AgentDto, state: AgentsUiState, vm: AgentsViewModel) {
    val d = state.detail
    val f = state.form
    val editable = (d ?: a).editable.toSet()
    val iterations = f.maxIterations.toIntOrNull()
    val iterationsError = "max_iterations" in editable && (iterations == null || iterations !in 1..AgentGroups.MAX_ITERATIONS)
    val promptError = "system_prompt" in editable && f.systemPrompt.isBlank()
    ModalBottomSheet(onDismissRequest = { if (!state.saving) vm.closeEdit() }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("agentEditor"),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Column {
                Text(a.name, style = MaterialTheme.typography.titleLarge)
                SelectionContainer { Text(a.id, style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                Text(a.description, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
            }
            if (d == null) {
                CenterLoading()
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(tr("agents.edit.enabled") + if (!a.enabled) " (" + tr("agents.edit.offNote") + ")" else "", Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                    Switch(a.enabled, { vm.toggle(a) }, Modifier.testTag("agentEnabled"))
                }
                d.unavailableReason?.let { Text(it, color = toneColor("warn"), style = MaterialTheme.typography.bodySmall) }
                d.unavailableDetail?.let { Text(it, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall) }
                if ("model" in editable) {
                    val names = state.models
                    val options = listOf("" to tr("agents.edit.activeChatModel")) +
                        names.map { it to it } +
                        listOfNotNull(d.model?.takeIf { it !in names }?.let { it to "$it " + tr("agents.edit.modelNotInstalled") })
                    ChoiceField(tr("agents.edit.model"), f.model, options, { v -> vm.setForm { it.copy(model = v) } })
                }
                if ("max_iterations" in editable) {
                    OutlinedTextField(
                        f.maxIterations, { v -> vm.setForm { it.copy(maxIterations = v.filter(Char::isDigit)) } }, Modifier.fillMaxWidth(),
                        label = { Text(tr("agents.edit.maxIterations")) }, singleLine = true, isError = iterationsError,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        supportingText = if (iterationsError) ({ Text(tr("agents.edit.iterationsRange", "max" to AgentGroups.MAX_ITERATIONS)) }) else null,
                    )
                }
                Text(tr("agents.edit.instructions"), style = MaterialTheme.typography.titleSmall)
                Text(tr("agents.edit.instructionsHelp"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if ("system_prompt" in editable) {
                    OutlinedTextField(
                        f.systemPrompt, { v -> vm.setForm { it.copy(systemPrompt = v) } }, Modifier.fillMaxWidth(), minLines = 8, maxLines = 20,
                        isError = promptError,
                        supportingText = if (promptError) ({ Text(tr("agents.edit.instructionsEmpty")) }) else null,
                    )
                } else {
                    d.systemPrompt?.takeIf { it.isNotBlank() }?.let { OutlinedTextField(it, {}, Modifier.fillMaxWidth(), readOnly = true, minLines = 4) }
                    Text(tr("agents.edit.plannerPrompt"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                val tools = d.toolsDetail.orEmpty()
                Text(tr("agents.edit.toolsHeading", "count" to tools.size), style = MaterialTheme.typography.titleSmall)
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    tools.forEach { t ->
                        Column {
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text(t.name, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.Medium)
                                if (!t.installed) Text("· " + tr("agents.edit.toolNotInstalled"), color = toneColor("warn"), style = MaterialTheme.typography.bodySmall)
                                else if (t.requiresApproval) Text("· " + tr("agents.edit.toolNeedsApproval"), color = toneColor("warn"), style = MaterialTheme.typography.bodySmall)
                            }
                            t.description?.takeIf { it.isNotBlank() }?.let {
                                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                TextButton(onClick = { d?.let { vm.askReset(it) } }, enabled = d != null && d.edits.isNotEmpty()) {
                    Text(tr("agents.actions.resetToDefault"), color = if (d != null && d.edits.isNotEmpty()) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface.copy(alpha = 0.38f))
                }
                OutlinedButton(onClick = { vm.openTest(a) }, enabled = d != null) {
                    Icon(Icons.Default.PlayArrow, null, Modifier.size(18.dp)); Text(tr("agents.actions.test"))
                }
            }
            if (d != null && d.edits.isEmpty()) {
                Text(tr("agents.edit.nothingChanged"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = vm::closeEdit, enabled = !state.saving) { Text(tr("common.cancel")) }
                Spacer(Modifier.size(8.dp))
                Button(onClick = vm::save, enabled = d != null && !iterationsError && !promptError && !state.saving, modifier = Modifier.testTag("saveAgent")) {
                    if (state.saving) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                    else Text(tr("agents.edit.save"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

/** The Test dialog. Run really runs the agent (or, for the orchestrator, only makes its plan). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AgentTestSheet(t: AgentTestRun, vm: AgentsViewModel) {
    val orchestrator = t.agent.isOrchestrator
    ModalBottomSheet(onDismissRequest = { vm.openTest(null) }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("agentTest"),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            SheetTitle(tr("agents.test.title", "name" to t.agent.name))
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
                Text(
                    if (orchestrator) tr("agents.test.planOnly") else tr("agents.test.realRun"), Modifier.padding(12.dp),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSecondaryContainer,
                )
            }
            OutlinedTextField(t.message, { v -> vm.editTest { it.copy(message = v) } }, Modifier.fillMaxWidth(), minLines = 3, label = { Text(tr("agents.test.message")) })
            OutlinedTextField(
                t.context, { v -> vm.editTest { it.copy(context = v) } }, Modifier.fillMaxWidth(), minLines = 3,
                label = { Text(tr("agents.test.context")) },
                textStyle = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                isError = t.badContext,
            )
            if (t.badContext) NoticeBar(Msg.of("agents.test.invalidContext", error = true), { vm.editTest { it.copy(badContext = false) } })
            t.failure?.let { e -> NoticeBar(Msg.raw(errorText(e), error = true), { vm.editTest { it.copy(failure = null) } }) }
            t.result?.let { r -> TestResult(r, orchestrator) }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = { vm.openTest(null) }) { Text(tr("common.close")) }
                Spacer(Modifier.size(8.dp))
                Button(onClick = vm::runTest, enabled = !t.running && t.message.isNotBlank(), modifier = Modifier.testTag("runAgentTest")) {
                    if (t.running) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                    else Icon(Icons.Default.PlayArrow, null, Modifier.size(18.dp))
                    Spacer(Modifier.size(6.dp))
                    Text(tr("agents.test.run"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@Composable
private fun TestResult(r: JsonObject, orchestrator: Boolean) {
    val ok = AgentTest.ok(r, orchestrator)
    val headline = when {
        ok && orchestrator -> tr("agents.test.planMade")
        ok -> tr("agents.test.complete", "iterations" to AgentTest.iterations(r))
        else -> AgentTest.error(r) ?: tr("agents.test.failed")
    }
    val colors = MaterialTheme.colorScheme
    Card(colors = CardDefaults.cardColors(containerColor = if (ok) colors.primaryContainer else colors.errorContainer)) {
        Text(headline, Modifier.padding(12.dp), color = if (ok) colors.onPrimaryContainer else colors.onErrorContainer)
    }
    Card(colors = CardDefaults.cardColors(containerColor = colors.surfaceContainerHigh)) {
        SelectionContainer {
            Text(
                PrettyJson.encodeToString(JsonObject.serializer(), r), Modifier.padding(12.dp).horizontalScroll(rememberScrollState()),
                fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}
