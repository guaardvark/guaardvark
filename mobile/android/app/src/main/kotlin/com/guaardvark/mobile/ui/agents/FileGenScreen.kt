package com.guaardvark.mobile.ui.agents

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.library.Msg

private const val NONE = "__none__"

@Composable
fun FileGenScreen(onAddKey: (String) -> Unit, onOpenJobs: () -> Unit, vm: FileGenViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.start() }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }
    var section by rememberSaveable { mutableStateOf("batch") }

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp).imePadding().testTag("fileGen"),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(section == "batch", { section = "batch" }, { Text(tr("fileGeneration.page.batchTitle")) })
                FilterChip(section == "single", { section = "single" }, { Text(tr("fileGeneration.page.singleTitle"), maxLines = 1) })
            }
            state.refused?.let { RefusalNotice(it, addKey) }
            if (state.loading && state.rules.isEmpty()) CenterLoading()
            if (section == "batch") BatchCard(state, vm, onOpenJobs) else SingleCard(state, vm)
            Spacer(Modifier.height(24.dp))
        }
    }
}

@Composable
private fun Radio(label: String, selected: Boolean, enabled: Boolean, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().selectable(selected, enabled = enabled, role = Role.RadioButton, onClick = onClick).padding(vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RadioButton(selected, null, enabled = enabled)
        Text(label, Modifier.padding(start = 8.dp), style = MaterialTheme.typography.bodyMedium)
    }
}

/** The batch card. */
@Composable
private fun BatchCard(state: FileGenUiState, vm: FileGenViewModel, onOpenJobs: () -> Unit) {
    val b = state.batch
    val busy = state.batchBusy
    val competitors = b.client?.competitorUrls.orEmpty()
    state.prereqFailed?.let { (step, err) ->
        NoticeBar(
            Msg.raw(tr("fileGeneration.page.prerequisitesFailed", "error" to tr("fileGeneration.page.loadErrors.$step", "error" to err)), error = true),
            vm::dismissBatch,
        )
    }
    state.batchFeedback?.let { NoticeBar(it, vm::dismissBatch) }
    state.csvStarted?.let { s ->
        Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer)) {
            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(
                    tr(
                        "fileGeneration.page.csvStarted",
                        "message" to (s.message ?: tr("fileGeneration.page.csvDone")), "details" to s.details, "jobId" to s.jobId, "taskId" to s.taskId,
                    ),
                    color = MaterialTheme.colorScheme.onPrimaryContainer, style = MaterialTheme.typography.bodyMedium,
                )
                Row {
                    // The page points at the Task Manager; on the phone that is the Jobs screen.
                    OutlinedButton(onClick = onOpenJobs) { Text(tr("navigation.items.jobs")) }
                    Spacer(Modifier.weight(1f))
                    androidx.compose.material3.TextButton(onClick = vm::dismissBatch) { Text(tr("common.dismiss")) }
                }
            }
        }
    }

    Text(tr("fileGeneration.page.outputFormat"), style = MaterialTheme.typography.titleSmall)
    Radio(tr("fileGeneration.page.formatCsv"), b.format == "csv", !busy) { vm.edit { it.copy(format = "csv") } }
    Radio(tr("fileGeneration.page.formatXml"), b.format == "xml", !busy) { vm.edit { it.copy(format = "xml") } }
    Text(
        (if (b.format == "csv") tr("fileGeneration.page.csvDescription") else tr("fileGeneration.page.xmlDescription")) + " " + tr("fileGeneration.page.requiresRule"),
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    OutlinedTextField(
        b.filename, { v -> vm.edit { it.copy(filename = v) } }, Modifier.fillMaxWidth(), singleLine = true, enabled = !busy,
        label = { Text(tr("fileGeneration.page.outputFilename", "format" to b.format.uppercase())) },
        placeholder = { Text(tr("fileGeneration.page.outputFilenamePlaceholder", "extension" to b.format)) },
    )
    ChoiceField(
        tr("fileGeneration.page.promptRule"), b.ruleId?.toString() ?: NONE,
        listOf(NONE to "—") + state.batchRules.map { r -> r.id.toString() to tr("fileGeneration.page.ruleOption", "name" to r.name, "id" to r.id, "type" to r.type) },
        { v -> vm.edit { it.copy(ruleId = v.toIntOrNull()) } }, help = tr("fileGeneration.page.promptRuleHelp"), enabled = !busy,
    )
    ChoiceField(
        tr("fileGeneration.page.project"), b.project?.id?.toString() ?: NONE,
        listOf(NONE to "—") + state.projects.map { p -> p.id.toString() to p.name.ifBlank { tr("fileGeneration.page.idOption", "id" to p.id) } },
        { v -> vm.edit { it.copy(project = state.projects.firstOrNull { p -> p.id.toString() == v }) } }, enabled = !busy,
    )
    ChoiceField(
        tr("fileGeneration.page.clientWebsite"), b.websiteId?.toString() ?: NONE,
        listOf(NONE to "—") + state.websites.map { w ->
            w.id.toString() to (w.url.ifBlank { tr("fileGeneration.page.websiteOption", "id" to w.id) }) + " · " +
                tr("fileGeneration.page.websiteOptionDetails", "client" to (w.client?.name ?: tr("fileGeneration.page.unknown")), "project" to (w.project?.name ?: tr("fileGeneration.page.unknown")))
        },
        { v -> vm.pickWebsite(v.toIntOrNull()) }, help = tr("fileGeneration.page.clientWebsiteHelp"), enabled = !busy && !state.loading,
    )
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(tr("fileGeneration.page.competitorWebsite"), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        Text(tr("fileGeneration.page.useCompetitors"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Switch(b.useClientCompetitors, vm::setUseCompetitors, Modifier.padding(start = 6.dp), enabled = !busy)
    }
    Text(tr("fileGeneration.page.useCompetitorsTooltip"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    OutlinedTextField(
        b.targetWebsite, { v -> vm.edit { it.copy(targetWebsite = v) } }, Modifier.fillMaxWidth(), singleLine = true,
        enabled = !busy && !(b.useClientCompetitors && competitors.isEmpty()),
        label = { Text(if (b.useClientCompetitors) tr("fileGeneration.page.competitorFromClient") else tr("fileGeneration.page.competitorManual")) },
        placeholder = { Text(if (b.useClientCompetitors) tr("fileGeneration.page.competitorAutoPlaceholder") else tr("fileGeneration.page.competitorManualPlaceholder")) },
        supportingText = {
            Text(
                when {
                    !b.useClientCompetitors -> tr("fileGeneration.page.competitorManualHelp")
                    competitors.isNotEmpty() -> tr("fileGeneration.page.competitorUsing", "url" to competitors.first())
                    else -> tr("fileGeneration.page.competitorNone")
                },
            )
        },
    )
    OutlinedTextField(
        b.pageCount.toString(), { v -> vm.edit { it.copy(pageCount = v.filter(Char::isDigit).toIntOrNull()?.coerceAtMost(1000) ?: 10) } },
        Modifier.fillMaxWidth(), singleLine = true, enabled = !busy,
        label = { Text(tr("fileGeneration.page.pageCount")) }, supportingText = { Text(tr("fileGeneration.page.pageCountHelp")) },
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
    )
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(tr("fileGeneration.page.enhancedContext"), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        Switch(b.enhanced, { v -> vm.edit { it.copy(enhanced = v) } }, enabled = !busy)
    }
    ChoiceField(
        tr("fileGeneration.page.client"), b.client?.id?.toString() ?: NONE,
        listOf(NONE to "—") + state.clients.map { c -> c.id.toString() to c.name.ifBlank { tr("fileGeneration.page.idOption", "id" to c.id) } },
        { v -> vm.pickClient(v.toIntOrNull()) }, help = tr("fileGeneration.page.clientHelp"), enabled = !busy && !state.loading,
    )
    ChoiceField(
        tr("fileGeneration.page.model"), b.model,
        listOf("" to tr("fileGeneration.page.defaultModel", "model" to (state.currentModel ?: tr("fileGeneration.page.none")))) + state.models.map { it to it },
        { v -> vm.edit { it.copy(model = v) } }, enabled = !busy && !state.loading,
    )
    OutlinedTextField(
        b.items, { v -> vm.edit { it.copy(items = v) } }, Modifier.fillMaxWidth(), minLines = 5, maxLines = 15, enabled = !busy,
        label = { Text(tr("fileGeneration.page.itemsLabel")) }, placeholder = { Text(tr("dialogs.taskAction.itemsPlaceholder")) },
    )
    Text(tr("fileGeneration.page.insertTitle"), style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 6.dp))
    Text(tr("fileGeneration.page.insertDescription"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    Text(tr("fileGeneration.page.insertPosition"), style = MaterialTheme.typography.titleSmall)
    Radio(tr("fileGeneration.page.insertNone"), b.insertPosition == "none", !busy) { vm.edit { it.copy(insertPosition = "none") } }
    Radio(tr("fileGeneration.page.insertTop"), b.insertPosition == "top", !busy) { vm.edit { it.copy(insertPosition = "top") } }
    Radio(tr("fileGeneration.page.insertBottom"), b.insertPosition == "bottom", !busy) { vm.edit { it.copy(insertPosition = "bottom") } }
    if (b.insertPosition != "none") {
        OutlinedTextField(
            b.insertContent, { v -> vm.edit { it.copy(insertContent = v) } }, Modifier.fillMaxWidth(), minLines = 3, maxLines = 8, enabled = !busy,
            placeholder = { Text(tr("fileGeneration.page.insertPlaceholder")) },
        )
    }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = vm::saveAsTask, enabled = !busy && b.filename.isNotBlank() && b.ruleId != null) { Text(tr("fileGeneration.page.saveAsTask")) }
        OutlinedButton(onClick = vm::duplicate, enabled = !busy && b.filename.isNotBlank()) { Text(tr("fileGeneration.page.duplicate")) }
        OutlinedButton(onClick = vm::clear, enabled = !busy) { Text(tr("fileGeneration.page.clearForm")) }
    }
    Button(
        onClick = vm::startBatch, enabled = !busy && !state.loading && b.ready,
        modifier = Modifier.fillMaxWidth().height(52.dp).testTag("startFileGen"),
    ) {
        if (busy) CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
        else Text(tr("fileGeneration.page.start"))
    }
}

/** The single-file card: the model writes and runs code that writes the file. */
@Composable
private fun SingleCard(state: FileGenUiState, vm: FileGenViewModel) {
    val f = state.single
    val busy = state.singleBusy
    state.singleFeedback?.let { NoticeBar(it, vm::dismissSingle) }
    Text(
        tr("fileGeneration.page.advancedChip"),
        style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.tertiary,
    )
    Text(tr("fileGeneration.page.singleDescription"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    OutlinedTextField(
        f.filename, { v -> vm.editSingle { it.copy(filename = v) } }, Modifier.fillMaxWidth(), singleLine = true, enabled = !busy,
        label = { Text(tr("fileGeneration.page.singleFilename")) },
    )
    ChoiceField(
        tr("fileGeneration.page.codeRule"), f.ruleId?.toString() ?: NONE,
        listOf(NONE to "—") + state.codeRules.map { r ->
            r.id.toString() to tr("fileGeneration.page.codeRuleOption", "name" to r.name, "command" to (r.commandLabel ?: tr("fileGeneration.page.noCommand")), "type" to r.type)
        },
        { v -> vm.editSingle { it.copy(ruleId = v.toIntOrNull()) } }, help = tr("fileGeneration.page.codeRuleHelp"), enabled = !busy,
    )
    OutlinedTextField(
        f.instructions, { v -> vm.editSingle { it.copy(instructions = v) } }, Modifier.fillMaxWidth(), minLines = 6, enabled = !busy,
        label = { Text(tr("fileGeneration.page.instructions")) }, placeholder = { Text(tr("fileGeneration.page.instructionsPlaceholder")) },
    )
    Button(
        onClick = vm::generateSingle, enabled = !busy && f.filename.isNotBlank() && f.instructions.isNotBlank(),
        modifier = Modifier.fillMaxWidth().testTag("generateSingleFile"),
    ) {
        if (busy) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
        else Text(tr("fileGeneration.page.generateSingle"))
    }
}
