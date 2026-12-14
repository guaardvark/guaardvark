package com.guaardvark.mobile.ui.agents

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.ArrowUpward
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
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
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.RuleDto
import com.guaardvark.mobile.net.RuleItem
import com.guaardvark.mobile.net.Rules
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.library.Msg

@Composable
private fun kindColor(kind: String): Color = when (kind) {
    "COMMAND" -> MaterialTheme.colorScheme.primary
    "SYSTEM" -> MaterialTheme.colorScheme.error
    "LEARNED" -> MaterialTheme.colorScheme.tertiary
    else -> Color(0xFFFF9800)
}

/** The page's sortable columns. */
private val SORTS = listOf("name", "id", "x_column", "target_models", "is_active")

private fun sortKey(r: RuleDto, by: String): String = when (by) {
    "id" -> "%010d".format(r.id)
    "x_column" -> when {
        r.type == "COMMAND_RULE" -> "1_" + r.commandLabel.orEmpty()
        r.name == "qa_default" || r.name == "global_default_chat_system_prompt" -> "2_SYSTEM"
        else -> "3_PROMPT"
    }.lowercase()
    "target_models" -> r.targets.joinToString(", ").lowercase()
    "is_active" -> if (r.isActive) "1" else "0"
    else -> r.name.orEmpty().lowercase()
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RulesScreen(onAddKey: (String) -> Unit, vm: RulesViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.start() }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }
    val clipboard = LocalClipboardManager.current
    var menuFor by remember { mutableStateOf<RuleItem?>(null) }
    var sortBy by rememberSaveable { mutableStateOf("name") }
    var desc by rememberSaveable { mutableStateOf(false) }
    val sorted = state.items.sortedBy { sortKey(it.rule, sortBy) }.let { if (desc) it.reversed() else it }
    val sortLabels = mapOf(
        "name" to tr("dialogs.ruleAction.name"), "id" to tr("rules.page.columns.id"), "x_column" to tr("rules.page.columns.x"),
        "target_models" to tr("rules.page.columns.targetModels"), "is_active" to tr("rules.page.columns.status"),
    )

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("rules"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            item {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(!state.learnedOnly, { vm.setLearned(false) }, { Text(tr("rules.page.filterAll")) })
                    FilterChip(state.learnedOnly, { vm.setLearned(true) }, { Text(tr("rules.page.filterLearned")) })
                    Spacer(Modifier.weight(1f))
                    Button(onClick = { vm.openEditor(null) }, enabled = !state.loading, modifier = Modifier.testTag("newRule")) {
                        Icon(Icons.Default.Add, null, Modifier.size(18.dp)); Spacer(Modifier.size(4.dp)); Text(tr("rules.page.new"))
                    }
                }
            }
            if (state.learnedOnly) item {
                Text(tr("rules.page.learnedNote"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    MenuChip(tr("settingsMemory.filters.sort"), sortBy, SORTS.map { it to sortLabels.getValue(it) }, { sortBy = it }, active = false)
                    IconButton(onClick = { desc = !desc }) { Icon(if (desc) Icons.Outlined.ArrowDownward else Icons.Outlined.ArrowUpward, null) }
                }
            }
            state.error?.let { e -> item { LoadError(e, addKey) { vm.refresh() } } }
            state.notice?.let { n -> item { NoticeBar(n, { vm.notify(null) }) } }
            when {
                state.loading && state.items.isEmpty() -> item { CenterLoading() }
                state.items.isEmpty() && state.error == null -> item {
                    if (state.learnedOnly) EmptyCard(tr("rules.page.emptyLearnedTitle"), hint = tr("rules.page.emptyLearnedDescription"))
                    else EmptyCard(tr("rules.page.emptyTitle"), hint = tr("rules.page.emptyDescription"))
                }
                else -> {
                    items(sorted, key = { it.rule.id }) { item ->
                        RuleCard(item, onOpen = { vm.openEditor(item.rule) }, onToggle = { vm.toggle(item) }, onMenu = { menuFor = item })
                    }
                    item {
                        val total = state.total ?: state.items.size
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                tr("rules.page.total", "total" to total) + if (state.items.size < total) " " + tr("rules.page.showing", "shown" to state.items.size) else "",
                                Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            if (state.items.size < total) {
                                TextButton(onClick = { vm.loadMore() }, enabled = !state.loadingMore) {
                                    Text(if (state.loadingMore) tr("rules.page.loadingMore") else tr("rules.page.loadMore"))
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    menuFor?.let { item ->
        val r = item.rule
        ModalBottomSheet(onDismissRequest = { menuFor = null }) {
            Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 12.dp)) {
                Text(r.name ?: tr("rules.page.unnamed"), Modifier.padding(horizontal = 20.dp, vertical = 8.dp), style = MaterialTheme.typography.titleMedium)
                HorizontalDivider()
                MenuRow(tr("rules.page.menu.edit")) { menuFor = null; vm.openEditor(r) }
                MenuRow(if (r.isActive) tr("rules.page.menu.deactivate") else tr("rules.page.menu.activate")) { menuFor = null; vm.toggle(item) }
                MenuRow(tr("rules.page.menu.duplicate")) { menuFor = null; vm.duplicate(item) }
                MenuRow(tr("rules.page.menu.linkToProjects")) { menuFor = null; vm.openLinks(r) }
                MenuRow(tr("rules.page.menu.copyId")) { menuFor = null; clipboard.setText(AnnotatedString(r.id.toString())) }
                MenuRow(tr("rules.page.menu.delete"), danger = true) { menuFor = null; vm.askDelete(r) }
            }
        }
    }

    state.editor?.let { ed -> RuleSheet(ed, vm) }
    state.links?.let { l -> LinksSheet(l, vm) }
    state.confirmDelete?.let { r ->
        AlertDialog(
            onDismissRequest = { vm.askDelete(null) },
            title = { Text(r.name ?: tr("rules.page.unnamed")) },
            text = { Text(tr("rules.page.deleteConfirm")) },
            confirmButton = { TextButton(onClick = vm::confirmDelete) { Text(tr("rules.page.menu.delete"), color = MaterialTheme.colorScheme.error) } },
            dismissButton = { TextButton(onClick = { vm.askDelete(null) }) { Text(tr("dialogs.shared.cancel")) } },
        )
    }
}

@Composable
private fun RuleCard(item: RuleItem, onOpen: () -> Unit, onToggle: () -> Unit, onMenu: () -> Unit) {
    val r = item.rule
    val column = Rules.column(r)
    val kind = when (column) { "SYSTEM" -> "SYSTEM"; "PROMPT" -> "PROMPT"; else -> "COMMAND" }
    Card(Modifier.fillMaxWidth().clickable(onClick = onOpen).testTag("rule-${r.id}")) {
        Column(Modifier.padding(start = 14.dp, top = 10.dp, bottom = 8.dp, end = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(
                            r.name?.takeIf { it.isNotBlank() } ?: tr("rules.page.unnamed"), Modifier.weight(1f, fill = false),
                            style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis,
                        )
                        if (r.level == "LEARNED") SmallTag(tr("rules.page.learnedChip"), color = kindColor("LEARNED"))
                    }
                    Text("#${r.id}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, fontFamily = FontFamily.Monospace)
                }
                Switch(r.isActive, { onToggle() }, Modifier.testTag("ruleActive-${r.id}"))
                IconButton(onClick = onMenu) { Icon(Icons.Default.MoreVert, tr("rules.page.menu.edit")) }
            }
            Text(
                r.description?.takeIf { it.isNotBlank() } ?: tr("rules.page.noDescription"),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                SmallTag(
                    when (column) { "SYSTEM" -> tr("rules.page.typeSystem"); "PROMPT" -> tr("rules.page.typePrompt"); else -> column },
                    color = kindColor(kind),
                )
                SmallTag(if (r.isActive) tr("rules.page.active") else tr("rules.page.inactive"), color = if (r.isActive) Color(0xFF4CAF50) else MaterialTheme.colorScheme.onSurfaceVariant)
                if (Rules.ALL_MODELS in r.targets) SmallTag(tr("rules.page.allModels"))
                else {
                    r.targets.take(2).forEach { SmallTag(it) }
                    if (r.targets.size > 2) SmallTag("+${r.targets.size - 2}")
                }
            }
        }
    }
}

/** RuleActionModal as a full-height sheet. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun RuleSheet(ed: RuleEditor, vm: RulesViewModel) {
    val f = ed.form
    val isNew = ed.rule == null
    val (type, level) = Rules.typeAndLevel(f, ed.rule)
    val kind = Rules.kind(type, level)
    val commandRequired = type == "COMMAND_RULE"
    val commandLocked = !isNew && !commandRequired
    val nameLocked = !isNew && ed.rule?.name in Rules.LOOKED_UP_NAMES
    val (contentLabel, contentHelp) = when (type) {
        "PROMPT_TEMPLATE", "SYSTEM_PROMPT" -> tr("dialogs.ruleAction.content.promptLabel") to tr("dialogs.ruleAction.content.promptHelp")
        "QA_TEMPLATE" -> tr("dialogs.ruleAction.content.qaLabel") to tr("dialogs.ruleAction.content.qaHelp")
        "COMMAND_RULE" -> tr("dialogs.ruleAction.content.commandLabel") to tr("dialogs.ruleAction.content.commandHelp", "argsToken" to "{{args}}")
        else -> tr("dialogs.ruleAction.content.ruleLabel") to tr("dialogs.ruleAction.content.ruleHelp")
    }
    val kindDescription = when (kind) {
        "COMMAND" -> tr("dialogs.ruleAction.kinds.commandDescription")
        "SYSTEM" -> tr("dialogs.ruleAction.kinds.systemDescription")
        "LEARNED" -> if (ed.rule?.referenceId != null) tr("dialogs.ruleAction.kinds.learnedSaverule") else tr("dialogs.ruleAction.kinds.learnedBundle")
        else -> tr("dialogs.ruleAction.kinds.promptDescription")
    }
    val canSave = !ed.saving && f.name.isNotBlank() && f.ruleText.isNotBlank() && !(commandRequired && f.commandLabel.isBlank())
    ModalBottomSheet(onDismissRequest = vm::closeEditor, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("ruleEditor"),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            SheetTitle(
                if (isNew) tr("dialogs.ruleAction.createTitle")
                else tr("dialogs.ruleAction.editTitle", "name" to f.name.ifBlank { ed.rule?.name ?: tr("dialogs.ruleAction.ruleFallback") }),
            )
            ed.modelNotice?.let { NoticeBar(it, {}) }
            OutlinedTextField(
                f.name, { v -> vm.edit { it.copy(name = v) } }, Modifier.fillMaxWidth(), singleLine = true, enabled = !nameLocked,
                label = { Text(tr("dialogs.ruleAction.name") + " *") },
                supportingText = { Text(if (nameLocked) tr("dialogs.ruleAction.nameLocked") else tr("dialogs.ruleAction.nameHelp")) },
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("dialogs.ruleAction.active"), Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                Switch(f.active, { v -> vm.edit { it.copy(active = v) } })
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(tr("dialogs.ruleAction.type") + ":", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                SmallTag(tr("dialogs.ruleAction.kinds.${kind.lowercase()}"), color = kindColor(kind))
            }
            Text(
                kindDescription + if (!isNew) " " + tr("dialogs.ruleAction.keptOnSave", "level" to level, "type" to (type ?: tr("dialogs.ruleAction.noType"))) else "",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            OutlinedTextField(
                f.commandLabel, { v -> vm.edit { it.copy(commandLabel = v) } }, Modifier.fillMaxWidth(), singleLine = true, enabled = !commandLocked,
                label = { Text(tr("dialogs.ruleAction.command")) }, placeholder = { Text("/your-command") },
                isError = commandRequired && f.commandLabel.isBlank(),
                supportingText = {
                    Text(
                        when {
                            commandLocked -> tr("dialogs.ruleAction.commandLocked")
                            commandRequired && !isNew -> tr("dialogs.ruleAction.commandRequiredFixed")
                            commandRequired -> tr("dialogs.ruleAction.commandRequired")
                            else -> tr("dialogs.ruleAction.commandEmpty")
                        },
                    )
                },
            )
            OutlinedTextField(
                f.ruleText, { v -> vm.edit { it.copy(ruleText = v) } }, Modifier.fillMaxWidth(), minLines = 6, maxLines = 20,
                label = { Text("$contentLabel *") }, supportingText = { Text(contentHelp) },
            )
            OutlinedTextField(
                f.description, { v -> vm.edit { it.copy(description = v) } }, Modifier.fillMaxWidth(), minLines = 2,
                label = { Text(tr("dialogs.ruleAction.description")) }, supportingText = { Text(tr("dialogs.ruleAction.descriptionHelp")) },
            )
            TargetModels(f.targets, ed.models, onChange = { t -> vm.edit { it.copy(targets = t) } })
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                if (!isNew) {
                    TextButton(onClick = { ed.rule?.let(vm::openLinks) }, enabled = !ed.saving) { Text(tr("dialogs.ruleAction.links")) }
                    TextButton(onClick = { ed.rule?.let(vm::askDelete) }, enabled = !ed.saving) { Text(tr("dialogs.shared.delete"), color = MaterialTheme.colorScheme.error) }
                }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = vm::closeEditor, enabled = !ed.saving) { Text(tr("dialogs.shared.cancel")) }
                Button(onClick = vm::save, enabled = canSave, modifier = Modifier.testTag("saveRule")) {
                    Text(if (ed.saving) tr("dialogs.ruleAction.saving") else if (isNew) tr("dialogs.shared.create") else tr("dialogs.shared.save"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

/** The modal's target-model picker: All Models, or any of the installed models; a stored target stays until removed. */
@Composable
private fun TargetModels(targets: List<String>, models: List<String>?, onChange: (List<String>) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(tr("dialogs.ruleAction.targetModels"), style = MaterialTheme.typography.titleSmall)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            if (targets.isEmpty()) Text(tr("dialogs.ruleAction.targetPlaceholder"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            targets.forEach { t ->
                InputChip(
                    selected = true, onClick = { onChange(targets - t) },
                    label = { Text(if (t == Rules.ALL_MODELS) tr("dialogs.ruleAction.allModels") else t) },
                    trailingIcon = { Icon(Icons.Outlined.Close, null, Modifier.size(16.dp)) },
                )
            }
            Box {
                OutlinedButton(onClick = { open = true }, enabled = models != null) {
                    if (models == null) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Icon(Icons.Default.Add, null, Modifier.size(16.dp))
                }
                DropdownMenu(open, { open = false }) {
                    (listOf(Rules.ALL_MODELS) + models.orEmpty()).filter { it !in targets }.forEach { m ->
                        DropdownMenuItem(
                            text = { Text(if (m == Rules.ALL_MODELS) tr("dialogs.ruleAction.allModels") else m) },
                            onClick = {
                                open = false
                                // handleMultiSelectChange: All Models stands alone.
                                onChange(if (m == Rules.ALL_MODELS) listOf(m) else targets.filter { it != Rules.ALL_MODELS } + m)
                            },
                        )
                    }
                }
            }
        }
        Text(tr("dialogs.ruleAction.targetHelp"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** LinkingModal with its one tab, projects: search, tick, Save Links. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun LinksSheet(l: RuleLinks, vm: RulesViewModel) {
    var query by rememberSaveable { mutableStateOf("") }
    val items = tr("rules.page.linkProjects")
    ModalBottomSheet(onDismissRequest = vm::closeLinks, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("ruleLinks"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            SheetTitle(tr("dialogs.linking.title", "items" to items, "type" to "rule", "name" to (l.rule.name ?: tr("dialogs.linking.idFallback", "id" to l.rule.id))))
            l.error?.let { NoticeBar(Msg.raw(errorText(it), error = true), {}) }
            SearchField(query, { query = it }, tr("dialogs.linking.search", "items" to items))
            val projects = l.projects
            when {
                projects == null -> Text(tr("dialogs.linking.loading", "items" to items), style = MaterialTheme.typography.bodySmall)
                projects.isEmpty() -> Text(tr("dialogs.linking.noneToLink", "items" to items), style = MaterialTheme.typography.bodySmall)
                else -> {
                    val shown = projects.filter { it.name.contains(query, ignoreCase = true) }
                    if (shown.isEmpty()) Text(tr("dialogs.linking.noneMatching", "items" to items), style = MaterialTheme.typography.bodySmall)
                    shown.forEach { p ->
                        Row(Modifier.fillMaxWidth().clickable { vm.toggleLink(p.id) }, verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(p.id in l.linked, { vm.toggleLink(p.id) })
                            Column {
                                Text(p.name, style = MaterialTheme.typography.bodyLarge, fontWeight = if (p.id in l.linked) FontWeight.Medium else FontWeight.Normal)
                                Text(tr("dialogs.linking.idFallback", "id" to p.id), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = vm::closeLinks, enabled = !l.saving) { Text(tr("dialogs.shared.cancel")) }
                Spacer(Modifier.size(8.dp))
                Button(onClick = vm::saveLinks, enabled = !l.saving && l.projects != null) {
                    if (l.saving) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                    else Text(tr("dialogs.linking.saveLinks"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}
