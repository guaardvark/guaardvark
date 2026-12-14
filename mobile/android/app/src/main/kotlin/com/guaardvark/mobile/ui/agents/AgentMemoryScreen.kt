package com.guaardvark.mobile.ui.agents

import androidx.compose.foundation.background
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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.ArrowUpward
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.LessonParam
import com.guaardvark.mobile.net.Memories
import com.guaardvark.mobile.net.MemoryDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.SearchField

/** settingsMemory.filters.* for each filter value. */
private val TYPE_LABELS = mapOf(
    "fact" to "fact", "preference" to "preference", "note" to "note", "lesson" to "lesson",
    "belief_update" to "beliefUpdate", "snippet" to "snippet",
)
private val SOURCE_LABELS = mapOf(
    "manual" to "manual", "chat" to "chat", "cli" to "cli", "agent" to "agent",
    "lesson_summary" to "lessonSummary", "learned_from_feedback" to "feedback", "candidate_recipe" to "candidateRecipe",
)
private val STATUS_LABELS = mapOf("all" to "allStatus", "active" to "active", "archived" to "archived", "wrong" to "wrong")

@Composable
private fun f(key: String) = tr("settingsMemory.filters.$key")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AgentMemoryScreen(onAddKey: (String) -> Unit, vm: AgentMemoryViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.start() }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }
    val clipboard = LocalClipboardManager.current
    var menuFor by remember { mutableStateOf<MemoryDto?>(null) }
    val q = state.query

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("agentMemory"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            item {
                Text(tr("settingsMemory.intro"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            item {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SearchField(
                        q.search, { v -> vm.setQuery({ it.copy(search = v) }, applyNow = v.isEmpty()) }, tr("settingsMemory.searchPlaceholder"),
                        Modifier.weight(1f),
                    )
                    TextButton(onClick = { vm.apply() }) { Text(tr("settingsMemory.search")) }
                }
            }
            item {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(0.dp)) {
                    MenuChip(
                        f("type"), q.type,
                        listOf("" to f("allTypes")) + Memories.TYPES.map { it to f(TYPE_LABELS.getValue(it)) },
                        { v -> vm.setQuery({ it.copy(type = v) }, applyNow = true) },
                    )
                    MenuChip(
                        f("source"), q.source,
                        listOf("" to f("allSources")) + Memories.SOURCES.map { it to f(SOURCE_LABELS.getValue(it)) },
                        { v -> vm.setQuery({ it.copy(source = v) }, applyNow = true) },
                    )
                    MenuChip(
                        f("status"), q.status, Memories.STATUSES.map { it to f(STATUS_LABELS.getValue(it)) },
                        { v -> vm.setQuery({ it.copy(status = v) }, applyNow = true) }, active = q.status != "active",
                    )
                    MenuChip(
                        f("sort"), q.sort, listOf("rank" to f("rank"), "" to f("newest")),
                        { v -> vm.setQuery({ it.copy(sort = v) }, applyNow = true) }, active = false,
                    )
                }
            }
            item {
                Button(onClick = { vm.openAdd(true) }, modifier = Modifier.testTag("addMemory")) {
                    Icon(Icons.Default.Add, null, Modifier.size(18.dp))
                    Spacer(Modifier.size(6.dp))
                    Text(tr("settingsMemory.addMemory"))
                }
            }
            state.error?.let { e -> item { LoadError(e, addKey) { vm.refresh() } } }
            state.notice?.let { n -> item { NoticeBar(n, vm::dismissNotice) } }
            state.actionError?.let { e -> item { ActionError(e, addKey, vm::dismissActionError) } }
            when {
                state.loading && state.memories.isEmpty() -> item { CenterLoading() }
                state.memories.isEmpty() -> item {
                    EmptyCard(if (state.error != null) tr("settingsMemory.loadFailed") else tr("settingsMemory.empty"))
                }
                else -> {
                    items(state.memories, key = { it.id }) { m ->
                        MemoryCard(m, onOpen = { vm.openEdit(m) }, onMenu = { menuFor = m })
                    }
                    item {
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            val total = state.total ?: state.memories.size
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    tr("settingsMemory.total", "count" to total) +
                                        if (state.memories.size < total) " " + tr("settingsMemory.showing", "count" to state.memories.size) else "",
                                    Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                                if (state.memories.size < total) {
                                    TextButton(onClick = { vm.loadMore() }, enabled = !state.loadingMore) {
                                        Text(if (state.loadingMore) tr("settingsMemory.loading") else tr("settingsMemory.loadMore"))
                                    }
                                }
                            }
                            TextButton(onClick = { vm.askDelete("all") }, modifier = Modifier.testTag("clearAllMemories")) {
                                Text(tr("settingsMemory.clearAll"), color = MaterialTheme.colorScheme.error)
                            }
                        }
                    }
                }
            }
        }
    }

    // The table's row menu, as a sheet.
    menuFor?.let { m ->
        ModalBottomSheet(onDismissRequest = { menuFor = null }) {
            Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 12.dp)) {
                Text(m.content, Modifier.padding(horizontal = 20.dp, vertical = 8.dp), maxLines = 3, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                HorizontalDivider()
                MenuRow(tr("settingsMemory.menu.edit")) { menuFor = null; vm.openEdit(m) }
                MenuRow(tr("settingsMemory.menu.copy")) { menuFor = null; clipboard.setText(AnnotatedString(m.content)) }
                if ((m.status ?: "active") != "active") MenuRow(tr("settingsMemory.menu.restore")) { menuFor = null; vm.setStatus(m, "active") }
                MenuRow(tr("settingsMemory.menu.archive"), enabled = m.status != "archived") { menuFor = null; vm.setStatus(m, "archived") }
                MenuRow(tr("settingsMemory.menu.markWrong"), enabled = m.status != "wrong") { menuFor = null; vm.setStatus(m, "wrong") }
                MenuRow(tr("settingsMemory.menu.delete"), danger = true) { menuFor = null; vm.askDelete(m.id) }
            }
        }
    }

    if (state.adding) AddMemorySheet(state.addBusy, onClose = { vm.openAdd(false) }, onSave = vm::add)
    state.editing?.let { m -> EditMemorySheet(m, state, vm) }
    state.lesson?.let { d -> LessonSheet(d, vm) }

    if (state.mergePicker) MergePicker(state, vm)
    if (state.mergeConfirm) {
        val target = state.memories.firstOrNull { it.id == state.mergeTargetId }
        ConfirmActionDialog(
            title = tr("settingsMemory.mergeConfirm.title"),
            description = tr("settingsMemory.mergeConfirm.description"),
            facts = listOf(
                tr("settingsMemory.mergeConfirm.source") to (state.editText.ifBlank { state.editing?.content.orEmpty() }.take(120).ifBlank { "#${state.editing?.id}" }),
                tr("settingsMemory.mergeConfirm.target") to (target?.content.orEmpty().take(120).ifBlank { "#${state.mergeTargetId}" }),
            ),
            keeps = tr("settingsMemory.mergeConfirm.keeps"),
            confirmLabel = tr("settingsMemory.mergeConfirm.merge"),
            busy = state.merging,
            onConfirm = vm::confirmMerge,
            onDismiss = { vm.askMerge(false) },
        )
    }
    state.pendingDelete?.let { target ->
        val all = target == "all"
        ConfirmActionDialog(
            title = if (all) tr("settingsMemory.deleteAllTitle") else tr("settingsMemory.deleteOneTitle"),
            description = if (all) tr("settingsMemory.deleteAllDescription") else state.memories.firstOrNull { it.id == target }?.content?.take(160)?.ifBlank { null },
            facts = if (all && state.total != null) listOf(tr("settingsMemory.factMemories") to state.total.toString()) else emptyList(),
            confirmLabel = if (all) tr("settingsMemory.deleteAll") else tr("settingsMemory.deleteMemory"),
            onConfirm = vm::confirmDelete,
            onDismiss = { vm.askDelete(null) },
        )
    }
}

@Composable
private fun MemoryCard(m: MemoryDto, onOpen: () -> Unit, onMenu: () -> Unit) {
    val lesson = Memories.lesson(m)
    val text = if (lesson != null) {
        val steps = tr("settingsMemory.lessonSteps", "count" to lesson.steps.size)
        val title = lesson.title.ifBlank { tr("settingsMemory.untitledLesson") }
        if (lesson.parameters.isNotEmpty()) {
            tr("settingsMemory.lessonSummaryWithParams", "title" to title, "steps" to steps, "params" to tr("settingsMemory.lessonParams", "count" to lesson.parameters.size))
        } else {
            tr("settingsMemory.lessonSummary", "title" to title, "steps" to steps)
        }
    } else m.content
    val status = m.status ?: "active"
    Card(Modifier.fillMaxWidth().clickable(onClick = onOpen).testTag("memory-${m.id}")) {
        Column(Modifier.padding(start = 14.dp, top = 10.dp, bottom = 10.dp, end = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.Top) {
                Text(
                    text, Modifier.weight(1f).padding(top = 4.dp), maxLines = 4, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.bodyMedium, fontWeight = if (lesson != null) FontWeight.SemiBold else FontWeight.Normal,
                )
                IconButton(onClick = onMenu) { Icon(Icons.Default.MoreVert, tr("settingsMemory.menu.edit")) }
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                SmallTag(if (lesson != null) "lesson" else m.type ?: "—")
                SmallTag(status, color = when (status) {
                    "wrong" -> MaterialTheme.colorScheme.error
                    "archived" -> MaterialTheme.colorScheme.onSurfaceVariant
                    else -> MaterialTheme.colorScheme.primary
                })
                Text(
                    listOfNotNull(shortTime(m.createdAt), m.source, m.rankScore?.let { tr("settingsMemory.columns.rank") + " " + it }).joinToString(" · "),
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, fontFamily = FontFamily.Monospace,
                )
            }
            if (m.tags.isNotEmpty()) {
                Text(m.tags.joinToString("  ") { "#$it" }, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
            }
        }
    }
}

@Composable
fun SmallTag(text: String, color: androidx.compose.ui.graphics.Color = MaterialTheme.colorScheme.onSurfaceVariant) {
    Text(
        text,
        Modifier
            .background(color.copy(alpha = 0.12f), androidx.compose.foundation.shape.RoundedCornerShape(50))
            .padding(horizontal = 8.dp, vertical = 2.dp),
        style = MaterialTheme.typography.labelSmall, color = color,
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AddMemorySheet(busy: Boolean, onClose: () -> Unit, onSave: (String, String, String) -> Unit) {
    var content by rememberSaveable { mutableStateOf("") }
    var type by rememberSaveable { mutableStateOf("fact") }
    var tags by rememberSaveable { mutableStateOf("") }
    ModalBottomSheet(onDismissRequest = { if (!busy) onClose() }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("addMemorySheet"),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            SheetTitle(tr("settingsMemory.add.title"))
            OutlinedTextField(
                content, { content = it }, Modifier.fillMaxWidth(), minLines = 3,
                label = { Text(tr("settingsMemory.add.content")) },
                placeholder = { Text(tr("settingsMemory.placeholders.$type")) },
            )
            ChoiceField(tr("settingsMemory.add.type"), type, Memories.ADD_TYPES.map { it to f(it) }, { type = it })
            OutlinedTextField(
                tags, { tags = it }, Modifier.fillMaxWidth(), singleLine = true,
                label = { Text(tr("settingsMemory.add.tags")) }, placeholder = { Text(tr("settingsMemory.add.tagsPlaceholder")) },
            )
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onClose, enabled = !busy) { Text(tr("settingsMemory.add.cancel")) }
                Spacer(Modifier.size(8.dp))
                Button(onClick = { onSave(content, type, tags) }, enabled = !busy && content.isNotBlank(), modifier = Modifier.testTag("saveMemory")) {
                    Text(if (busy) tr("settingsMemory.loading") else tr("settingsMemory.add.save"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun EditMemorySheet(m: MemoryDto, state: MemoryUiState, vm: AgentMemoryViewModel) {
    val busy = state.savingEdit
    val status = m.status ?: "active"
    ModalBottomSheet(onDismissRequest = { if (!busy) vm.closeEdit() }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("editMemorySheet"),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            SheetTitle(tr("settingsMemory.edit.title"), listOfNotNull(m.type, m.source, shortTime(m.createdAt)).joinToString(" · "))
            OutlinedTextField(
                state.editText, vm::setEditText, Modifier.fillMaxWidth(), minLines = 5,
                label = { Text(tr("settingsMemory.edit.content")) },
            )
            m.rankReason?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (status != "active") OutlinedButton(onClick = { vm.setStatus(m, "active") }) { Text(tr("settingsMemory.restore")) }
                OutlinedButton(onClick = { vm.setStatus(m, "archived") }, enabled = status != "archived") {
                    Text(if (status == "archived") tr("settingsMemory.archivedTooltip") else tr("settingsMemory.archive"))
                }
                OutlinedButton(onClick = { vm.setStatus(m, "wrong") }, enabled = status != "wrong") {
                    Text(if (status == "wrong") tr("settingsMemory.markedWrong") else tr("settingsMemory.markWrong"))
                }
                if (state.mergeCandidates.isNotEmpty()) {
                    OutlinedButton(onClick = { vm.openMergePicker(true) }, enabled = !busy) { Text(tr("settingsMemory.edit.mergeDuplicate")) }
                }
            }
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { vm.askDelete(m.id) }, enabled = !busy) { Text(tr("settingsMemory.edit.delete"), color = MaterialTheme.colorScheme.error) }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = vm::closeEdit, enabled = !busy) { Text(tr("settingsMemory.edit.cancel")) }
                Button(onClick = vm::saveEdit, enabled = !busy && state.editText.isNotBlank(), modifier = Modifier.testTag("saveMemoryEdit")) {
                    Text(if (busy) tr("settingsMemory.loading") else tr("settingsMemory.edit.save"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@Composable
private fun MergePicker(state: MemoryUiState, vm: AgentMemoryViewModel) {
    androidx.compose.material3.AlertDialog(
        onDismissRequest = { if (!state.merging) vm.openMergePicker(false) },
        title = { Text(tr("settingsMemory.mergePicker.title")) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(tr("settingsMemory.mergePicker.hint"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (state.mergeCandidates.isEmpty()) Text(tr("settingsMemory.mergePicker.none"))
                state.mergeCandidates.forEach { c ->
                    FilterChip(
                        selected = state.mergeTargetId == c.id, onClick = { vm.pickMergeTarget(c.id) },
                        label = { Text(c.content.trim().take(72).ifBlank { "#${c.id}" } + if (c.content.length > 72) "…" else "", maxLines = 3) },
                    )
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { vm.askMerge(true) }, enabled = state.mergeTargetId != null && !state.merging) {
                Text(tr("settingsMemory.mergePicker.merge"), color = MaterialTheme.colorScheme.error)
            }
        },
        dismissButton = { TextButton(onClick = { vm.openMergePicker(false) }) { Text(tr("settingsMemory.mergePicker.cancel")) } },
    )
}

/** LessonSummaryModal: the title, the steps in order (move, remove, add) and the parameters. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun LessonSheet(d: LessonDraft, vm: AgentMemoryViewModel) {
    val stepRequired = tr("dialogs.lessonSummary.stepRequired")
    ModalBottomSheet(onDismissRequest = { if (!d.saving) vm.closeLesson() }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("lessonSheet"),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            SheetTitle(tr("dialogs.lessonSummary.title"), tr("dialogs.lessonSummary.subtitle"))
            OutlinedTextField(d.title, { v -> vm.editLesson { it.copy(title = v) } }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(tr("dialogs.lessonSummary.titleLabel")) })
            Text(tr("dialogs.lessonSummary.steps"), style = MaterialTheme.typography.titleSmall)
            if (d.steps.isEmpty()) Text(tr("dialogs.lessonSummary.noSteps"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            d.steps.forEachIndexed { i, step ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("${i + 1}.", Modifier.padding(end = 6.dp), style = MaterialTheme.typography.bodyMedium)
                    OutlinedTextField(
                        step, { v -> vm.editLesson { l -> l.copy(steps = l.steps.toMutableList().also { it[i] = v }) } }, Modifier.weight(1f),
                        placeholder = { Text(tr("dialogs.lessonSummary.stepPlaceholder")) },
                    )
                    Column {
                        IconButton(onClick = { vm.editLesson { l -> l.copy(steps = l.steps.swap(i, i - 1)) } }, enabled = i > 0, modifier = Modifier.size(36.dp)) {
                            Icon(Icons.Outlined.ArrowUpward, tr("dialogs.lessonSummary.moveUp"), Modifier.size(18.dp))
                        }
                        IconButton(onClick = { vm.editLesson { l -> l.copy(steps = l.steps.swap(i, i + 1)) } }, enabled = i < d.steps.lastIndex, modifier = Modifier.size(36.dp)) {
                            Icon(Icons.Outlined.ArrowDownward, tr("dialogs.lessonSummary.moveDown"), Modifier.size(18.dp))
                        }
                    }
                    IconButton(onClick = { vm.editLesson { l -> l.copy(steps = l.steps.filterIndexed { j, _ -> j != i }) } }) {
                        Icon(Icons.Outlined.Close, tr("dialogs.lessonSummary.removeStep"))
                    }
                }
            }
            TextButton(onClick = { vm.editLesson { it.copy(steps = it.steps + "") } }) {
                Icon(Icons.Default.Add, null, Modifier.size(18.dp)); Spacer(Modifier.size(4.dp)); Text(tr("dialogs.lessonSummary.addStep"))
            }
            HorizontalDivider()
            Text(tr("dialogs.lessonSummary.parameters"), style = MaterialTheme.typography.titleSmall)
            Text(
                tr("dialogs.lessonSummary.parametersHelp").replace("<code>", "").replace("</code>", ""),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (d.params.isEmpty()) Text(tr("dialogs.lessonSummary.noParameters"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            d.params.forEachIndexed { i, p ->
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
                    Column(Modifier.padding(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            OutlinedTextField(
                                p.name, { v -> vm.editLesson { l -> l.copy(params = l.params.set(i, p.copy(name = v))) } }, Modifier.weight(1f), singleLine = true,
                                placeholder = { Text(tr("dialogs.lessonSummary.paramName")) },
                                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
                            )
                            IconButton(onClick = { vm.editLesson { l -> l.copy(params = l.params.filterIndexed { j, _ -> j != i }) } }) {
                                Icon(Icons.Outlined.Close, tr("dialogs.lessonSummary.removeParameter"))
                            }
                        }
                        OutlinedTextField(
                            p.description, { v -> vm.editLesson { l -> l.copy(params = l.params.set(i, p.copy(description = v))) } }, Modifier.fillMaxWidth(),
                            placeholder = { Text(tr("dialogs.lessonSummary.paramDescription")) },
                        )
                        OutlinedTextField(
                            p.example, { v -> vm.editLesson { l -> l.copy(params = l.params.set(i, p.copy(example = v))) } }, Modifier.fillMaxWidth(), singleLine = true,
                            placeholder = { Text(tr("dialogs.lessonSummary.paramExample")) },
                            keyboardActions = KeyboardActions.Default,
                        )
                    }
                }
            }
            TextButton(onClick = { vm.editLesson { it.copy(params = it.params + LessonParam("")) } }) {
                Icon(Icons.Default.Add, null, Modifier.size(18.dp)); Spacer(Modifier.size(4.dp)); Text(tr("dialogs.lessonSummary.addParameter"))
            }
            d.error?.let { Text(if (it == stepRequired) it else tr("dialogs.lessonSummary.saveFailed", "error" to it), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { vm.askDelete(d.id) }, enabled = !d.saving) { Text(tr("dialogs.shared.delete"), color = MaterialTheme.colorScheme.error) }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = vm::closeLesson, enabled = !d.saving) { Text(tr("dialogs.shared.cancel")) }
                Button(onClick = { vm.saveLesson(stepRequired) }, enabled = !d.saving) {
                    Text(if (d.saving) tr("dialogs.lessonSummary.saving") else tr("dialogs.shared.save"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

private fun <T> List<T>.swap(a: Int, b: Int): List<T> {
    if (b !in indices || a !in indices) return this
    return toMutableList().also { val t = it[a]; it[a] = it[b]; it[b] = t }
}

private fun <T> List<T>.set(i: Int, v: T): List<T> = toMutableList().also { it[i] = v }
