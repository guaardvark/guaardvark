package com.guaardvark.mobile.ui.agents

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.ArrowUpward
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ToolDto
import com.guaardvark.mobile.net.ToolForm
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.common.sideScroll
import com.guaardvark.mobile.ui.library.Msg
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

private val Pretty = Json { prettyPrint = true }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ToolsScreen(onAddKey: (String) -> Unit, vm: ToolsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.start() }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }
    val clipboard = LocalClipboardManager.current
    val copy = { text: String ->
        clipboard.setText(AnnotatedString(text))
        vm.notify(Msg.of("tools.copied"))
    }
    var section by rememberSaveable { mutableStateOf("tools") }
    var query by rememberSaveable { mutableStateOf("") }
    var sort by rememberSaveable { mutableStateOf("name") }
    var desc by rememberSaveable { mutableStateOf(false) }

    val q = query.lowercase()
    val shown = state.tools
        .filter { it.name.lowercase().contains(q) || it.description.lowercase().contains(q) }
        .let { list ->
            val sorted = when (sort) {
                "category" -> list.sortedBy { ToolForm.category(it.name, state.categories) }
                "params" -> list.sortedBy { it.parameters.size }
                else -> list.sortedBy { it.name.lowercase() }
            }
            if (desc) sorted.reversed() else sorted
        }

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("agentTools"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            item {
                Row(Modifier.sideScroll(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(section == "tools", { section = "tools" }, { Text(tr("tools.tabs.tools", "count" to state.tools.size)) })
                    FilterChip(section == "schemas", { section = "schemas" }, { Text(tr("tools.tabs.schemas")) })
                    FilterChip(section == "categories", { section = "categories" }, { Text(tr("tools.tabs.categories")) })
                }
            }
            state.error?.let { e -> item { LoadError(e, addKey) { vm.refresh() } } }
            state.notice?.let { n -> item { NoticeBar(n, { vm.notify(null) }) } }
            when (section) {
                "schemas" -> item {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            FilterChip(state.schemaFormat == "xml", { vm.setFormat("xml") }, { Text("XML") })
                            FilterChip(state.schemaFormat == "json", { vm.setFormat("json") }, { Text("JSON") })
                            Spacer(Modifier.weight(1f))
                            TextButton(onClick = { state.schemas?.let(copy) }, enabled = !state.schemas.isNullOrEmpty()) {
                                Icon(Icons.Outlined.ContentCopy, null, Modifier.size(18.dp)); Spacer(Modifier.size(6.dp)); Text(tr("tools.schemas.copyAll"))
                            }
                        }
                        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
                            SelectionContainer {
                                Text(
                                    state.schemas?.ifEmpty { null } ?: tr("tools.schemas.loading"),
                                    Modifier.padding(12.dp).horizontalScroll(rememberScrollState()),
                                    fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall,
                                )
                            }
                        }
                    }
                }
                "categories" -> items(state.categories.entries.toList(), key = { "cat-" + it.key }) { (cat, names) ->
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(cat.replaceFirstChar { it.uppercase() }, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                                Text(names.size.toString(), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                names.forEach { n ->
                                    AssistChip(onClick = { state.tools.firstOrNull { it.name == n }?.let { vm.openTest(it) } }, label = { Text(n) })
                                }
                            }
                        }
                    }
                }
                else -> {
                    item {
                        SearchField(query, { query = it }, tr("tools.searchPlaceholder"))
                    }
                    item {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            MenuChip(
                                tr("settingsMemory.filters.sort"), sort,
                                listOf("name" to tr("tools.table.name"), "category" to tr("tools.table.category"), "params" to tr("tools.table.params")),
                                { if (it == sort) desc = !desc else { sort = it; desc = false } }, active = false,
                            )
                            IconButton(onClick = { desc = !desc }) {
                                Icon(if (desc) Icons.Outlined.ArrowDownward else Icons.Outlined.ArrowUpward, null)
                            }
                        }
                    }
                    when {
                        state.loading && state.tools.isEmpty() -> item { CenterLoading() }
                        shown.isEmpty() && state.error == null -> item { EmptyCard(tr("tools.noMatch", "query" to query)) }
                        else -> items(shown, key = { it.name }) { t ->
                            ToolCard(t, ToolForm.category(t.name, state.categories), onTest = { vm.openTest(t) }, onCopy = { copy(t.name) })
                        }
                    }
                }
            }
        }
    }

    state.test?.let { t -> ToolTestSheet(t, vm, addKey) }
}

@Composable
private fun ToolCard(t: ToolDto, category: String, onTest: () -> Unit, onCopy: () -> Unit) {
    val required = t.parameters.filter { it.value.required }.keys
    val optional = t.parameters.filter { !it.value.required }.keys
    Card(Modifier.fillMaxWidth().clickable(onClick = onTest).testTag("tool-${t.name}")) {
        Column(Modifier.padding(start = 14.dp, end = 6.dp, top = 12.dp, bottom = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(t.name, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, fontFamily = FontFamily.Monospace)
                SmallTag(category, color = MaterialTheme.colorScheme.primary)
            }
            Text(t.description, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 4, overflow = TextOverflow.Ellipsis)
            if (t.parameters.isEmpty()) {
                Text(tr("tools.parameters") + ": " + tr("tools.table.noParams"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            } else {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    required.forEach { SmallTag("$it*", color = MaterialTheme.colorScheme.error) }
                    optional.forEach { SmallTag(it) }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                FilledTonalButton(onClick = onTest) {
                    Icon(Icons.Default.PlayArrow, null, Modifier.size(18.dp)); Spacer(Modifier.size(4.dp)); Text(tr("tools.card.test"))
                }
                Spacer(Modifier.weight(1f))
                IconButton(onClick = onCopy) { Icon(Icons.Outlined.ContentCopy, tr("tools.copyName")) }
            }
        }
    }
}

/** The page's Test dialog: one field per parameter, Execute only once every required one has a value. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ToolTestSheet(t: ToolTestRun, vm: ToolsViewModel, addKey: () -> Unit) {
    val missing = ToolForm.missing(t.tool, t.values)
    ModalBottomSheet(onDismissRequest = { vm.openTest(null) }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("toolTest"),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            SheetTitle(tr("tools.test.title", "name" to t.tool.name))
            Text(t.tool.description, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (t.tool.requiresApproval) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
                    Text(tr("tools.test.noApprovalWarning"), Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onTertiaryContainer, style = MaterialTheme.typography.bodySmall)
                }
            }
            if (t.tool.parameters.isNotEmpty()) Text(tr("tools.parameters"), style = MaterialTheme.typography.titleSmall)
            t.tool.parameters.forEach { (name, p) ->
                val value = t.values[name].orEmpty()
                if (ToolForm.isBool(p)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(name + if (p.required) " *" else "", style = MaterialTheme.typography.bodyMedium, fontFamily = FontFamily.Monospace)
                            Text("${p.description} (${p.type})", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        Switch(value == "true", { vm.setValue(name, it.toString()) })
                    }
                } else {
                    val isMissing = name in missing
                    val numeric = p.type in setOf("int", "integer", "float", "number")
                    val long = p.type == "string" && name.contains("content")
                    OutlinedTextField(
                        value, { vm.setValue(name, it) }, Modifier.fillMaxWidth(),
                        label = { Text(name + if (p.required) " *" else "") },
                        isError = isMissing, singleLine = !long, minLines = if (long) 3 else 1,
                        keyboardOptions = KeyboardOptions(keyboardType = if (numeric) KeyboardType.Number else KeyboardType.Text),
                        supportingText = {
                            Text(if (isMissing) tr("tools.test.requiredHelper", "description" to p.description, "type" to p.type) else "${p.description} (${p.type})")
                        },
                    )
                }
            }
            t.failure?.let { e ->
                if (e is GxError.Refused) RefusalNotice(e, addKey)
                else NoticeBar(Msg.raw(errorText(e), error = true), {})
            }
            t.result?.let { r -> ToolResult(r) }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = { vm.openTest(null) }) { Text(tr("common.close")) }
                Spacer(Modifier.size(8.dp))
                Button(onClick = vm::execute, enabled = !t.running && missing.isEmpty(), modifier = Modifier.testTag("executeTool")) {
                    if (t.running) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                    else Icon(Icons.Default.PlayArrow, null, Modifier.size(18.dp))
                    Spacer(Modifier.size(6.dp))
                    Text(tr("tools.test.execute"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@Composable
private fun ToolResult(r: JsonObject) {
    val ok = ToolForm.succeeded(r)
    val colors = MaterialTheme.colorScheme
    Text(tr("tools.test.result"), style = MaterialTheme.typography.titleSmall)
    Card(colors = CardDefaults.cardColors(containerColor = if (ok) colors.primaryContainer else colors.errorContainer)) {
        Text(
            if (ok) tr("tools.test.succeeded") else ToolForm.error(r) ?: tr("tools.test.failed"), Modifier.padding(12.dp),
            color = if (ok) colors.onPrimaryContainer else colors.onErrorContainer,
        )
    }
    Card(colors = CardDefaults.cardColors(containerColor = colors.surfaceContainerHigh)) {
        SelectionContainer {
            Text(
                Pretty.encodeToString(JsonObject.serializer(), r), Modifier.padding(12.dp).horizontalScroll(rememberScrollState()),
                fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}
