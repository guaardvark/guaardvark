package com.guaardvark.mobile.ui.code

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.BugReport
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Code
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.FormatAlignLeft
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Save
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.SmartToy
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.LinearProgressIndicator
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
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.common.edgeFade
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.common.sideScroll
import kotlinx.coroutines.launch

@Composable
fun CodeEditorScreen(nav: CodeNav, vm: CodeEditorViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pull.refreshing.collectAsStateWithLifecycle()
    LiveWhileShown(vm::setActive)
    var editorOpen by rememberSaveable { mutableStateOf(false) }
    var confirmClose by remember { mutableStateOf<CodeTab?>(null) }
    val askClose = { t: CodeTab -> if (t.dirty) confirmClose = t else vm.close(t.id) }

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("codeEditor"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (!editorOpen) state.notice?.let { n -> item { NoticeCard(n, vm::clearNotice) } }
            state.refusal?.let { r -> item { RefusalNotice(r, nav.addKey) } }
            item {
                CodeSection(tr("code.page.title"), trailing = {
                    if (state.savingSession) Text(tr("code.page.saving"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    else state.lastSessionSave?.let { Text(tr("code.page.saved"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary) }
                }) {
                    if (!state.sessionLoaded && state.refusal == null) LinearProgressIndicator(Modifier.fillMaxWidth())
                    if (state.tabs.isEmpty()) {
                        Text(tr("codeEditor.card.noFiles"), style = MaterialTheme.typography.titleSmall)
                        Text(tr("codeEditor.card.emptyHint"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        state.tabs.forEachIndexed { i, t ->
                            TabChip(t, i == state.active, onOpen = { vm.select(i); editorOpen = true }, onClose = { askClose(t) })
                        }
                    }
                }
            }
            item { FilesCard(state, vm, onOpened = { editorOpen = true }) }
            if (state.output.isNotEmpty()) item { OutputCard(state.output, vm::clearOutput) }
        }
    }

    val current = state.current
    if (editorOpen && current != null) {
        EditorPanel(state, current, vm, nav, onClose = { editorOpen = false }, onCloseTab = askClose)
    }

    confirmClose?.let { t ->
        AlertDialog(
            onDismissRequest = { confirmClose = null },
            title = { Text(tr("codeEditor.unsaved.title")) },
            text = { Text(tr("codeEditor.unsaved.message", "name" to t.name.ifEmpty { tr("codeEditor.tabs.untitled") })) },
            confirmButton = { TextButton(onClick = { vm.close(t.id); confirmClose = null }) { Text(tr("codeEditor.unsaved.discard")) } },
            dismissButton = { TextButton(onClick = { confirmClose = null }) { Text(tr("codeEditor.actions.cancel")) } },
        )
    }
}

@Composable
private fun TabChip(t: CodeTab, selected: Boolean, onOpen: () -> Unit, onClose: () -> Unit) {
    InputChip(
        selected = selected, onClick = onOpen,
        label = { Text((if (t.dirty) "● " else "") + t.name.ifEmpty { tr("codeEditor.tabs.untitled") }, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        leadingIcon = { Icon(if (t.source == TabSource.LIVE_REPO) Icons.Default.Code else Icons.Default.Description, null, Modifier.size(16.dp)) },
        trailingIcon = { Icon(Icons.Default.Close, tr("codeEditor.actions.close"), Modifier.size(16.dp).clickable(onClick = onClose)) },
    )
}

@Composable
private fun FilesCard(state: CodeEditorUiState, vm: CodeEditorViewModel, onOpened: () -> Unit) {
    val b = state.browse
    CodeSection(tr("codeEditor.fileTree.title")) {
        SearchField(state.query, vm::setQuery, tr("codeEditor.search.placeholder"))
        val results = state.searchResults
        if (results != null) {
            if (results.isEmpty()) EmptyLine(tr("code.fileTree.empty"))
            results.forEach { f -> FileRow(f) { vm.openFile(f); if (CodeTab.CODE_FILE.containsMatchIn(f.filename)) onOpened() } }
            return@CodeSection
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            val atRoot = !b.repo && (b.path == "/" || b.path.isEmpty())
            IconButton(onClick = { vm.up() }, enabled = !atRoot) { Icon(Icons.AutoMirrored.Filled.ArrowBack, null) }
            Text(
                if (b.repo) "/__repo__/" + b.path else b.path, Modifier.weight(1f),
                fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            if (b.repo) Pill(tr("documents.codeViewer.liveRepoChip"), Tone.INFO)
        }
        if (b.loading) LinearProgressIndicator(Modifier.fillMaxWidth())
        b.error?.let { e -> Text(errorText(e), color = MaterialTheme.colorScheme.error) }
        if (!b.loading && b.error == null && b.folders.isEmpty() && b.files.isEmpty()) EmptyLine(tr("codeEditor.fileTree.empty"))
        b.folders.forEach { f ->
            Row(
                Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable { vm.open(f) },
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Icon(if (f.liveRepo) Icons.Default.Code else Icons.Default.Folder, null, tint = MaterialTheme.colorScheme.primary)
                Text(f.name, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (f.liveRepo && !b.repo) Pill(tr("documents.codeViewer.liveRepoChip"), Tone.INFO)
            }
        }
        b.files.forEach { f -> FileRow(f) { vm.openFile(f); if (CodeTab.CODE_FILE.containsMatchIn(f.filename)) onOpened() } }
    }
}

@Composable
private fun FileRow(f: FileDto, onClick: () -> Unit) {
    val code = CodeTab.CODE_FILE.containsMatchIn(f.filename)
    Row(
        Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable(onClick = onClick),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(if (code) Icons.Default.Code else Icons.Default.Description, null, tint = if (code) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.outline)
        Column(Modifier.weight(1f)) {
            Text(f.filename, maxLines = 1, overflow = TextOverflow.Ellipsis, color = if (code) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.outline)
            f.path?.takeIf { it != f.filename }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        }
    }
}

@Composable
private fun OutputCard(output: List<OutputEntry>, onClear: () -> Unit) {
    CodeSection(tr("codeEditor.output.title"), trailing = { TextButton(onClick = onClear) { Text(tr("codeEditor.output.clear")) } }) {
        output.forEach { e ->
            Text(e.label, style = MaterialTheme.typography.labelMedium, color = when (e.kind) { "error" -> MaterialTheme.colorScheme.error; "warning" -> MaterialTheme.colorScheme.tertiary; else -> MaterialTheme.colorScheme.primary })
            MonoBlock(if (e.message == CodeEditorViewModel.NO_OUTPUT) tr("code.page.noOutput") else e.message, maxHeight = 220.dp)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun EditorPanel(state: CodeEditorUiState, tab: CodeTab, vm: CodeEditorViewModel, nav: CodeNav, onClose: () -> Unit, onCloseTab: (CodeTab) -> Unit) {
    var editing by rememberSaveable(tab.id) { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var searchOpen by remember { mutableStateOf(false) }
    var outputOpen by remember { mutableStateOf(false) }
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()
    val runLabel = tr("code.page.runLabel", "language" to "{{language}}")
    val debugToolTemplate = tr("code.page.debugLabelTool", "tool" to "{{tool}}")
    val words = DebugWords(tr("code.page.debugLabel"), { tool -> debugToolTemplate.replace("{{tool}}", tool) }, tr("code.page.noProblems"))
    val fileName = tab.name.ifEmpty { tr("codeEditor.tabs.untitled") }
    val codeBlock = { text: String -> "```${tab.language}\n$text\n```" }
    val from = tab.filePath ?: "the editor"

    FullScreenPanel(
        title = (if (tab.dirty) "● " else "") + fileName,
        subtitle = tab.filePath,
        back = true,
        onClose = onClose,
        actions = {
            if (tab.editable) {
                IconButton(onClick = { editing = !editing }, modifier = Modifier.testTag("editMode")) {
                    Icon(if (editing) Icons.Default.Visibility else Icons.Default.Edit, if (editing) tr("documents.codeViewer.viewMode") else tr("documents.codeViewer.editMode"))
                }
            }
            IconButton(onClick = { vm.save() }, enabled = tab.dirty && tab.editable && state.busy == null, modifier = Modifier.testTag("saveFile")) {
                if (state.busy == "save") CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp) else Icon(Icons.Default.Save, tr("documents.codeViewer.save"))
            }
            IconButton(onClick = { menu = true }) { Icon(Icons.Default.MoreVert, tr("codeEditor.card.tabOptions")) }
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem({ Text(tr("codeEditor.search.title")) }, onClick = { menu = false; searchOpen = true }, leadingIcon = { Icon(Icons.Default.Search, null) })
                DropdownMenuItem({ Text(tr("codeEditor.output.title") + if (state.output.isNotEmpty()) " (${state.output.size})" else "") }, onClick = { menu = false; outputOpen = true })
                HorizontalDivider()
                // The editor's chat actions, sent to the phone's chat with the code as the web page words them.
                val selection = tab.content
                DropdownMenuItem({ Text(tr("codeEditor.contextMenu.ask")) }, leadingIcon = { Icon(Icons.Default.SmartToy, null) }, onClick = {
                    menu = false; nav.openChat("Regarding this code from $from:\n\n${codeBlock(selection)}\n\nWhat does this do and are there any issues?", false)
                })
                DropdownMenuItem({ Text(tr("codeEditor.card.fixWithAi")) }, onClick = { menu = false; nav.openChat("Fix any issues in this code from $from:\n\n${codeBlock(selection)}", false) })
                DropdownMenuItem({ Text(tr("codeEditor.card.explainCode")) }, onClick = { menu = false; nav.openChat("Explain this code from $from:\n\n${codeBlock(selection)}", false) })
                DropdownMenuItem({ Text(tr("codeEditor.card.optimizeCode")) }, onClick = { menu = false; nav.openChat("Optimize this code from $from and explain what changed:\n\n${codeBlock(selection)}", false) })
                HorizontalDivider()
                DropdownMenuItem({ Text(tr("codeEditor.actions.close")) }, leadingIcon = { Icon(Icons.Default.Close, null) }, onClick = { menu = false; onCloseTab(tab) })
            }
        },
    ) {
        state.notice?.let { n -> Box(Modifier.padding(horizontal = 12.dp, vertical = 4.dp)) { NoticeCard(n, vm::clearNotice) } }
        if (state.tabs.size > 1) {
            val strip = rememberLazyListState()
            LazyRow(Modifier.padding(horizontal = 8.dp).edgeFade(strip), state = strip, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                itemsIndexed(state.tabs, key = { _, t -> t.id }) { i, t ->
                    FilterChip(i == state.active, { vm.select(i) }, label = { Text((if (t.dirty) "● " else "") + t.name.ifEmpty { tr("codeEditor.tabs.untitled") }, maxLines = 1) })
                }
            }
        }
        // QuickActionsCard: Run, Format, Debug, Build.
        Row(Modifier.fillMaxWidth().sideScroll().padding(horizontal = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            val ready = tab.loadState == CodeTab.LOADED && tab.content.isNotEmpty() && state.busy == null
            AssistChip(onClick = { vm.run { lang -> runLabel.replace("{{language}}", lang) }; outputOpen = true }, enabled = ready, label = { Text(tr("codeEditor.quickActions.run")) }, leadingIcon = { Icon(Icons.Default.PlayArrow, null, Modifier.size(16.dp)) })
            AssistChip(onClick = { vm.format() }, enabled = ready && tab.editable, label = { Text(tr("codeEditor.quickActions.format")) }, leadingIcon = { Icon(Icons.Default.FormatAlignLeft, null, Modifier.size(16.dp)) })
            AssistChip(onClick = { vm.debug(words); outputOpen = true }, enabled = ready, label = { Text(tr("codeEditor.quickActions.debug")) }, leadingIcon = { Icon(Icons.Default.BugReport, null, Modifier.size(16.dp)) })
            // The web page has no build target for its projects yet and says why.
            AssistChip(onClick = {}, enabled = false, label = { Text(tr("codeEditor.quickActions.build")) }, leadingIcon = { Icon(Icons.Default.Build, null, Modifier.size(16.dp)) })
            if (state.busy != null && state.busy != "save") CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
        }
        val lines = remember(tab.content) { tab.content.lines() }
        Text(
            tr("code.page.metrics", "lines" to lines.size, "characters" to tab.content.length, "functions" to FUNCTIONS.findAll(tab.content).count()) +
                (if (!tab.editable && tab.loadState == CodeTab.LOADED) " · " + tr("documents.codeViewer.liveRepoChip") else ""),
            Modifier.padding(horizontal = 12.dp, vertical = 2.dp), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Box(Modifier.weight(1f).fillMaxWidth().background(Color(0xFF15171A))) {
            when (tab.loadState) {
                CodeTab.LOADING -> Text(tr("codeEditor.card.loadingTab", "name" to fileName), Modifier.align(Alignment.Center), color = Color.White.copy(alpha = 0.7f))
                CodeTab.FAILED -> Text(
                    tr("codeEditor.card.tabFailed", "name" to fileName, "error" to (tab.loadError ?: tr("codeEditor.tabs.unknownError"))),
                    Modifier.align(Alignment.Center).padding(24.dp), color = MaterialTheme.colorScheme.error,
                )
                else -> if (editing && tab.editable) CodeEditField(tab.content, vm::edit) else CodeReader(lines, listState)
            }
        }
    }

    if (searchOpen) {
        SearchSheet(vm, onDismiss = { searchOpen = false }, onJump = { hit ->
            vm.select(hit.tab); editing = false; searchOpen = false
            scope.launch { listState.scrollToItem((hit.line - 1).coerceAtLeast(0)) }
        })
    }
    if (outputOpen) {
        ModalBottomSheet(onDismissRequest = { outputOpen = false }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(tr("codeEditor.output.title"), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                    TextButton(onClick = vm::clearOutput) { Text(tr("codeEditor.output.clear")) }
                }
                if (state.busy == "run" || state.busy == "debug") LinearProgressIndicator(Modifier.fillMaxWidth())
                if (state.output.isEmpty()) EmptyLine(tr("codeEditor.output.empty"))
                state.output.asReversed().forEach { e ->
                    Text(e.label, style = MaterialTheme.typography.labelMedium, color = when (e.kind) { "error" -> MaterialTheme.colorScheme.error; "warning" -> MaterialTheme.colorScheme.tertiary; else -> MaterialTheme.colorScheme.primary })
                    MonoBlock(if (e.message == CodeEditorViewModel.NO_OUTPUT) tr("code.page.noOutput") else e.message, maxHeight = 320.dp)
                }
            }
        }
    }
}

/** CodeEditorPage's functions count: function declarations and arrow functions assigned to a const. */
private val FUNCTIONS = Regex("""function\s+\w+|const\s+\w+\s*=\s*\(""")

/** The reader: numbered lines, scrolled sideways together, fast on long files. */
@Composable
private fun CodeReader(lines: List<String>, listState: androidx.compose.foundation.lazy.LazyListState) {
    val gutter = (lines.size.toString().length * 8 + 12).dp
    val sideways = rememberScrollState()
    androidx.compose.foundation.text.selection.SelectionContainer {
        LazyColumn(Modifier.fillMaxSize().testTag("codeReader"), state = listState, contentPadding = PaddingValues(vertical = 6.dp)) {
            itemsIndexed(lines) { i, line ->
                Row {
                    Text(
                        "${i + 1}", Modifier.width(gutter).padding(end = 8.dp), color = Color(0xFF6B7280),
                        fontFamily = FontFamily.Monospace, fontSize = 11.sp, lineHeight = 16.sp, textAlign = androidx.compose.ui.text.style.TextAlign.End,
                    )
                    Text(
                        line, Modifier.horizontalScroll(sideways), color = Color(0xFFE5E7EB),
                        fontFamily = FontFamily.Monospace, fontSize = 12.sp, lineHeight = 16.sp, softWrap = false,
                    )
                }
            }
        }
    }
}

/** The editor: plain monospace text, scrolled both ways, the keyboard's own editing. */
@Composable
private fun CodeEditField(text: String, onChange: (String) -> Unit) {
    var value by remember { mutableStateOf(androidx.compose.ui.text.input.TextFieldValue(text)) }
    LaunchedEffect(text) { if (text != value.text) value = value.copy(text = text) }
    BasicTextField(
        value = value,
        onValueChange = { v -> value = v; if (v.text != text) onChange(v.text) },
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).horizontalScroll(rememberScrollState()).padding(10.dp).testTag("codeEditField"),
        textStyle = TextStyle(color = Color(0xFFE5E7EB), fontFamily = FontFamily.Monospace, fontSize = 12.sp, lineHeight = 16.sp),
        cursorBrush = SolidColor(Color(0xFF7FDBFF)),
        keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(autoCorrectEnabled = false, keyboardType = androidx.compose.ui.text.input.KeyboardType.Ascii),
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SearchSheet(vm: CodeEditorViewModel, onDismiss: () -> Unit, onJump: (CodeEditorViewModel.Hit) -> Unit) {
    var term by rememberSaveable { mutableStateOf("") }
    var replacement by rememberSaveable { mutableStateOf("") }
    var hits by remember { mutableStateOf<List<CodeEditorViewModel.Hit>?>(null) }
    var replacedCounts by remember { mutableStateOf<Pair<Int, Int>?>(null) }
    var noMatchTerm by remember { mutableStateOf<String?>(null) }
    var needTerm by remember { mutableIntStateOf(0) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(tr("codeEditor.search.title"), style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(term, { term = it }, Modifier.fillMaxWidth(), placeholder = { Text(tr("codeEditor.search.placeholder")) }, singleLine = true)
            OutlinedTextField(replacement, { replacement = it }, Modifier.fillMaxWidth(), placeholder = { Text(tr("codeEditor.search.replacePlaceholder")) }, singleLine = true)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { if (term.isBlank()) needTerm++ else { hits = vm.search(term); replacedCounts = null; noMatchTerm = null } }) {
                    Icon(Icons.Default.Search, null, Modifier.size(16.dp)); Spacer(Modifier.size(4.dp)); Text(tr("codeEditor.search.title"))
                }
                TextButton(onClick = {
                    if (term.isBlank()) { needTerm++; return@TextButton }
                    val (n, files) = vm.replaceAll(term, replacement)
                    hits = null
                    if (n == 0) { noMatchTerm = term; replacedCounts = null } else { replacedCounts = n to files; noMatchTerm = null }
                }) { Text(tr("codeEditor.search.replaceAll")) }
            }
            if (needTerm > 0 && term.isBlank()) Text(tr("codeEditor.search.needTerm"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
            noMatchTerm?.let { Text(tr("codeEditor.search.noMatches", "term" to it), style = MaterialTheme.typography.bodySmall) }
            replacedCounts?.let { (n, files) ->
                Text(
                    tr("codeEditor.search.replaced", "matches" to tr("codeEditor.search.matchCount", "count" to n), "files" to tr("codeEditor.search.fileCount", "count" to files)),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary,
                )
            }
            hits?.let { list ->
                if (list.isEmpty()) EmptyLine(tr("codeEditor.search.noResults"))
                list.take(300).forEach { h ->
                    Column(Modifier.fillMaxWidth().clickable { onJump(h) }.padding(vertical = 6.dp)) {
                        Text("${h.name} · " + tr("codeEditor.search.line", "line" to h.line), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(h.text, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
    }
}
