package com.guaardvark.mobile.ui.library

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Home
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.LinearProgressIndicator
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
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.i18n.LocalI18n
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.ui.common.ConfirmActionDialog
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.common.errorText

/** Text for a [Msg] whose arguments may themselves be messages (the skipped phrase inside a result line). */
@Composable
private fun bulkText(m: Msg): String {
    m.raw?.let { return it }
    val i18n = LocalI18n.current
    val locale = LocalConfiguration.current.locales[0]
    fun resolve(x: Msg): String = x.raw ?: i18n.t(x.key ?: "", locale, x.args.mapValues { (_, v) ->
        when (v) {
            is Msg -> resolve(v)
            is List<*> -> v.filterIsInstance<Msg>().joinToString("; ") { resolve(it) }
            else -> v
        }
    })
    return resolve(m)
}

/** The page's size line: under 1 MiB in whole KB (at least 1), under 1 GiB in MB, else GB. */
private fun importSize(bytes: Long): String = when {
    bytes < 1024L * 1024 -> "${maxOf(1, Math.round(bytes / 1024.0))} KB"
    bytes < 1024L * 1024 * 1024 -> "%.1f MB".format(bytes / 1048576.0)
    else -> "%.1f GB".format(bytes / 1073741824.0)
}

@Composable
fun BulkImportScreen(onAddKey: (String) -> Unit, onOpenFiles: () -> Unit, vm: BulkImportViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val context = LocalContext.current
    LaunchedEffect(Unit) { vm.start() }
    val pickFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri -> uri?.let(vm::pickedTree) }
    val pickFiles = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) vm.pickedFiles(uris.map { describe(context, it) })
    }
    var naming by remember { mutableStateOf(false) }
    var moreOptions by remember { mutableStateOf(false) }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize().testTag("bulkImport"), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(tr("upload.bulk.intro"), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (state.source != null || state.job != null) TextButton(onClick = vm::startOver, enabled = !state.starting) { Text(tr("upload.bulk.startOver")) }
                    TextButton(onClick = onOpenFiles) { Text(tr("upload.bulk.filesPage")) }
                }
            }
            state.notice?.let { n ->
                item {
                    Card(Modifier.fillMaxWidth().testTag("bulkNotice")) {
                        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(bulkText(n), Modifier.weight(1f).padding(vertical = 8.dp), color = if (n.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                            TextButton(onClick = vm::clearNotice) { Text(tr("common.dismiss")) }
                        }
                    }
                }
            }
            state.error?.let { e ->
                item { if (e is GxError.Refused) RefusalNotice(e, addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error) }
            }
            item { SourceCard(state, vm, onPickFolder = { pickFolder.launch(null) }, onPickFiles = { pickFiles.launch(arrayOf("*/*")) }) }
            item {
                ActionRow(state, vm, onNewFolder = { naming = true }, moreOptions = moreOptions, onToggleOptions = { moreOptions = !moreOptions })
            }
            if (moreOptions) item { OptionsCard(state, vm) }
            state.job?.let { job -> item { StatusCard(job, state, vm, onOpenFiles) } }
        }
    }

    if (naming) NewFolderDialog(onDismiss = { naming = false }, onSubmit = { naming = false; vm.newInto(it) })
    state.confirmMove?.let { job ->
        val source = (state.source as? ImportSource.Server)?.path
        val skipped = skippedMsg(job.stats?.skippedPrivate)
        ConfirmActionDialog(
            title = tr("upload.bulk.move.title"),
            description = tr("upload.bulk.move.description"),
            confirmLabel = tr("upload.bulk.move.confirm"),
            onConfirm = vm::confirmMove, onDismiss = vm::cancelMove,
            facts = listOfNotNull(
                tr("upload.bulk.move.filesFound") to (job.stats?.totalFiles ?: 0).toString(),
                source?.let { tr("upload.bulk.from.label") to state.shown(it) },
                tr("upload.bulk.into.label") to "Files › ${job.intoLabel}",
            ),
            keeps = if (skipped == null) tr("upload.bulk.move.keeps") else tr("upload.bulk.move.keepsWithSkipped", "skipped" to bulkText(skipped)),
            busy = state.starting,
        )
    }
    if (state.picker.open) ServerFolderPicker(state, vm, addKey)
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun SourceCard(state: BulkImportUiState, vm: BulkImportViewModel, onPickFolder: () -> Unit, onPickFiles: () -> Unit) {
    val busy = state.busy
    Card(Modifier.fillMaxWidth().testTag("importSource"), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            when (val src = state.source) {
                null -> {
                    Text(tr("upload.bulk.dropZone.prompt"), style = MaterialTheme.typography.titleSmall)
                    Text(stringResource(R.string.bulk_phone_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (state.reading) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                            Text(tr("common.loading"), style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilledTonalButton(onClick = onPickFolder, enabled = !busy && !state.reading, modifier = Modifier.testTag("chooseFolder")) { Text(tr("upload.bulk.dropZone.chooseFolder")) }
                        OutlinedButton(onClick = onPickFiles, enabled = !busy && !state.reading, modifier = Modifier.testTag("chooseFiles")) { Text(tr("upload.bulk.dropZone.chooseFiles")) }
                    }
                    HorizontalDivider(Modifier.padding(vertical = 4.dp))
                    Text(tr("upload.bulk.orServerFolder"), style = MaterialTheme.typography.titleSmall)
                    OutlinedButton(onClick = vm::openPicker, enabled = !busy, modifier = Modifier.testTag("browseServer")) { Text(tr("upload.bulk.browseServer")) }
                    val recent = state.recent.filter { it !in state.roots }.take(3)
                    if (recent.isNotEmpty() || state.roots.isNotEmpty()) {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            recent.forEach { p -> AssistChip(onClick = { vm.useServerFolder(p) }, enabled = !busy, label = { Text(state.shown(p), maxLines = 1, overflow = TextOverflow.Ellipsis) }) }
                            state.roots.forEach { p ->
                                AssistChip(
                                    onClick = { vm.useServerFolder(p) }, enabled = !busy,
                                    label = { Text(if (p == state.home) tr("messages.paths.home") else state.shown(p)) },
                                )
                            }
                        }
                    }
                }
                is ImportSource.Server -> {
                    Text(tr("upload.bulk.from.label"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(state.shown(src.path) + " · " + tr("upload.bulk.from.serverNote"), style = MaterialTheme.typography.bodyMedium)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        TextButton(onClick = vm::openPicker, enabled = !busy) { Text(tr("upload.bulk.from.change")) }
                        TextButton(onClick = vm::clearSource, enabled = !busy) { Text(tr("upload.bulk.from.clear")) }
                    }
                }
                is ImportSource.Phone -> {
                    Text(tr("upload.bulk.from.label"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    val parts = buildList {
                        add((src.topFolder?.let { "\"$it\" · " } ?: "") + tr("upload.bulk.from.filesAndSize", "count" to src.files.size, "size" to importSize(src.bytes)))
                        add(stringResource(R.string.bulk_from_phone))
                        skippedMsg(src.skipped)?.let { add(bulkText(Msg.of("upload.bulk.result.skipped", "what" to it))) }
                        if (src.tooLarge.isNotEmpty()) add(tr("upload.bulk.from.tooLargeLeftOut", "count" to src.tooLarge.size))
                    }
                    Text(parts.joinToString(" · "), style = MaterialTheme.typography.bodyMedium)
                    TextButton(onClick = vm::clearSource, enabled = !busy) { Text(tr("upload.bulk.from.clear")) }
                    // The page's guess at a drop better done on the machine: over 2000 files or 2 GiB.
                    if (src.files.size > 2000 || src.bytes > 2L * 1024 * 1024 * 1024) {
                        Text(stringResource(R.string.bulk_phone_big), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                    }
                }
            }
        }
    }
}

@Composable
private fun ActionRow(state: BulkImportUiState, vm: BulkImportViewModel, onNewFolder: () -> Unit, moreOptions: Boolean, onToggleOptions: () -> Unit) {
    val busy = state.busy
    var intoMenu by remember { mutableStateOf(false) }
    var waysMenu by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Box {
            OutlinedButton(onClick = { intoMenu = true }, enabled = !busy, modifier = Modifier.fillMaxWidth().testTag("intoSelect")) {
                Column(Modifier.weight(1f)) {
                    Text(tr("upload.bulk.into.label"), style = MaterialTheme.typography.labelSmall)
                    Text(
                        if (state.into.isNew) tr("upload.bulk.into.newFolder", "name" to state.into.name) else state.into.label,
                        maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                }
                Icon(Icons.Default.ArrowDropDown, null)
            }
            DropdownMenu(intoMenu, { intoMenu = false }) {
                Text(tr("upload.bulk.into.foldersInFiles"), Modifier.padding(horizontal = 16.dp, vertical = 6.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (state.into.isNew) {
                    DropdownMenuItem(text = { Text(tr("upload.bulk.into.newFolder", "name" to state.into.name)) }, onClick = { intoMenu = false })
                } else if (state.topFolders.none { it.intId == state.into.id }) {
                    DropdownMenuItem(text = { Text(state.into.label) }, onClick = { intoMenu = false })
                }
                state.topFolders.forEach { f ->
                    DropdownMenuItem(text = { Text(f.name) }, onClick = { intoMenu = false; vm.chooseInto(f) })
                }
                HorizontalDivider()
                DropdownMenuItem(text = { Text(tr("upload.bulk.into.newFolderOption")) }, onClick = { intoMenu = false; onNewFolder() })
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = onToggleOptions) { Text(if (moreOptions) tr("upload.bulk.fewerOptions") else tr("upload.bulk.moreOptions")) }
            Spacer(Modifier.weight(1f))
            val src = state.source
            val server = src is ImportSource.Server
            Button(onClick = { vm.startImport(ImportMode.IMPORT) }, enabled = src != null && !busy, modifier = Modifier.testTag("startImport")) {
                Text(if (src is ImportSource.Phone) tr("upload.bulk.action.importFiles", "count" to src.files.size) else tr("upload.bulk.action.import"))
            }
            Box {
                IconButton(onClick = { waysMenu = true }, enabled = src != null && !busy) { Icon(Icons.Default.ArrowDropDown, tr("upload.bulk.action.moreWays")) }
                DropdownMenu(waysMenu, { waysMenu = false }) {
                    WayItem(tr("upload.bulk.action.import"), tr("upload.bulk.action.importHint"), true) { waysMenu = false; vm.startImport(ImportMode.IMPORT) }
                    WayItem(tr("upload.bulk.action.previewOnly"), if (server) tr("upload.bulk.action.previewHint") else tr("upload.bulk.action.previewCounted"), server) {
                        waysMenu = false; vm.startImport(ImportMode.PREVIEW)
                    }
                    WayItem(tr("upload.bulk.action.importAndMove"), if (server) tr("upload.bulk.action.moveHint") else tr("upload.bulk.action.moveServerOnly"), server) {
                        waysMenu = false; vm.startImport(ImportMode.MOVE_PREVIEW)
                    }
                }
            }
        }
        if (state.source == null) Text(tr("upload.bulk.chooseFirst"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        else if (busy) Text(tr("upload.bulk.waitForImport"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun WayItem(label: String, hint: String, enabled: Boolean, onClick: () -> Unit) {
    DropdownMenuItem(
        text = {
            Column {
                Text(label)
                Text(hint, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        onClick = onClick, enabled = enabled,
    )
}

@Composable
private fun OptionsCard(state: BulkImportUiState, vm: BulkImportViewModel) {
    val busy = state.busy
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("upload.bulk.reindexMissing"), Modifier.weight(1f))
                Switch(state.reindexMissing, vm::setReindex, enabled = !busy, modifier = Modifier.testTag("reindexMissing"))
            }
            Text(tr("upload.bulk.reindexMissingTooltip"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (state.clients.isNotEmpty() || state.projects.isNotEmpty() || state.websites.isNotEmpty()) {
                HorizontalDivider()
                Text(tr("upload.bulk.links.linkTo"), style = MaterialTheme.typography.titleSmall)
                if (state.clients.isNotEmpty()) LinkSelect(tr("upload.bulk.links.client"), state.clientId, state.clients.map { it.id to it.name }, !busy) { vm.setLinks(client = it) }
                if (state.projects.isNotEmpty()) LinkSelect(tr("upload.bulk.links.project"), state.projectId, state.projects.map { it.id to it.name }, !busy) { vm.setLinks(project = it) }
                if (state.websites.isNotEmpty()) LinkSelect(tr("upload.bulk.links.website"), state.websiteId, state.websites.map { it.id to it.url }, !busy) { vm.setLinks(website = it) }
            }
        }
    }
}

@Composable
private fun LinkSelect(label: String, value: Int?, options: List<Pair<Int, String>>, enabled: Boolean, onChange: (Int?) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(onClick = { open = true }, enabled = enabled, modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.weight(1f)) {
                Text(label, style = MaterialTheme.typography.labelSmall)
                Text(options.firstOrNull { it.first == value }?.second ?: tr("upload.bulk.links.none"), maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Icon(Icons.Default.ArrowDropDown, null)
        }
        DropdownMenu(open, { open = false }) {
            DropdownMenuItem(text = { Text(tr("upload.bulk.links.none")) }, onClick = { open = false; onChange(null) })
            options.forEach { (id, name) -> DropdownMenuItem(text = { Text(name) }, onClick = { open = false; onChange(id) }) }
        }
    }
}

@Composable
private fun pillLabel(job: ImportJob): Pair<String, androidx.compose.ui.graphics.Color> {
    val c = MaterialTheme.colorScheme
    val errors = job.stats?.errors ?: 0
    val s = job.status.lowercase()
    return when {
        job.success && job.mode.preview -> tr("upload.bulk.pill.previewReady") to c.tertiary
        job.success && errors > 0 -> tr("upload.bulk.pill.finishedWithErrors", "count" to errors) to c.tertiary
        job.success -> tr("upload.bulk.pill.imported") to c.primary
        s == "error" || s == "failed" -> tr("upload.bulk.pill.failed") to c.error
        s == "stopped" -> tr("upload.bulk.pill.stopped") to c.tertiary
        s == "cancelled" -> tr("upload.bulk.pill.cancelled") to c.onSurfaceVariant
        s == "uploading" -> tr("upload.bulk.pill.uploading") to c.primary
        s == "queued" -> tr("upload.bulk.pill.queued") to c.onSurfaceVariant
        job.mode.preview -> tr("upload.bulk.pill.counting") to c.primary
        else -> tr("upload.bulk.pill.importing") to c.primary
    }
}

@Composable
private fun StatusCard(job: ImportJob, state: BulkImportUiState, vm: BulkImportViewModel, onOpenFiles: () -> Unit) {
    var showList by remember { mutableStateOf(false) }
    Card(Modifier.fillMaxWidth().testTag("importStatus")) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            val (label, color) = pillLabel(job)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(label, style = MaterialTheme.typography.labelLarge, color = color)
                job.jobId?.let { Text(tr("upload.bulk.status.jobTooltip", "id" to it.take(8)), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                Spacer(Modifier.weight(1f))
                if (job.fromPhone && !job.terminal) TextButton(onClick = vm::stop) { Text(tr("upload.bulk.status.stop")) }
            }
            val source = if (job.fromPhone) phoneSourceLabel(job) else job.sourceLabel?.let { bulkText(it) }
            Text(listOfNotNull(source, "→ Files › ${job.intoLabel}").joinToString(" "), style = MaterialTheme.typography.bodySmall)
            if (job.fromPhone && !job.terminal) Text(stringResource(R.string.bulk_keep_open), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (!job.terminal) {
                val p = job.progress
                if (p == null) LinearProgressIndicator(Modifier.fillMaxWidth()) else LinearProgressIndicator({ (p / 100).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth())
            }
            job.message?.let { Text(bulkText(it), style = MaterialTheme.typography.bodyMedium) }
            if (job.finishedAway) Text(tr("upload.bulk.job.finishedAway"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            val st = job.stats
            if (st != null && job.terminal) {
                val parts = buildList {
                    if (job.mode.preview) add(tr("upload.bulk.result.wouldImport", "count" to st.totalFiles))
                    else {
                        add(tr("upload.bulk.result.imported", "count" to st.imported))
                        if (st.skipped > 0) add(tr("upload.bulk.result.alreadyThere", "count" to st.skipped))
                        if (st.errors > 0) add(tr("upload.bulk.result.failed", "count" to st.errors))
                        if (st.queuedForIndexing > 0) add(tr("upload.bulk.result.queued", "count" to st.queuedForIndexing))
                    }
                    skippedMsg(st.skippedPrivate)?.let { add(bulkText(Msg.of("upload.bulk.result.skipped", "what" to it))) }
                }
                Text(parts.joinToString(" · "), style = MaterialTheme.typography.bodyMedium)
            }
            val list = if (job.mode.preview) st?.files.orEmpty() else job.failures + job.tooLarge.map { tr("upload.bulk.status.tooLargeFailure", "path" to it) }
            if (list.isNotEmpty() && job.terminal) {
                TextButton(onClick = { showList = !showList }, contentPadding = PaddingValues(0.dp)) {
                    Text(
                        when {
                            showList -> tr("upload.bulk.status.hideList")
                            job.mode.preview -> tr("upload.bulk.status.showFiles", "count" to list.size)
                            else -> tr("upload.bulk.status.showFailed", "count" to list.size)
                        },
                    )
                }
                if (showList) {
                    list.take(200).forEach { Text(it, style = MaterialTheme.typography.bodySmall) }
                    if (list.size > 200) Text(tr("upload.bulk.status.andMore", "count" to list.size - 200), style = MaterialTheme.typography.bodySmall)
                }
            }
            if (job.terminal) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (!job.mode.preview) FilledTonalButton(onClick = onOpenFiles) { Text(tr("upload.bulk.status.openFiles")) }
                    OutlinedButton(onClick = vm::startOver) { Text(tr("upload.bulk.status.importAnother")) }
                }
            }
        }
    }
}

/** The page's "From … (this computer)", worded for the phone. */
@Composable
private fun phoneSourceLabel(job: ImportJob): String? {
    val l = job.sourceLabel ?: return null
    return when (l.key) {
        "upload.bulk.job.fromBrowserFolder" -> stringResource(R.string.bulk_from_phone_folder, l.args["name"].toString())
        "upload.bulk.job.fromBrowserFiles" -> (l.args["count"] as? Int)?.let { pluralStringResource(R.plurals.bulk_from_phone_files, it, it) }
        else -> bulkText(l)
    }
}

@Composable
private fun NewFolderDialog(onDismiss: () -> Unit, onSubmit: (String) -> Unit) {
    var name by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(tr("upload.bulk.newFolder.title")) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(tr("upload.bulk.newFolder.description"), style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(name, { name = it }, label = { Text(tr("upload.bulk.newFolder.label")) }, singleLine = true, modifier = Modifier.fillMaxWidth().testTag("newFolderName"))
            }
        },
        confirmButton = { TextButton(onClick = { onSubmit(name) }, enabled = name.isNotBlank()) { Text(tr("upload.bulk.newFolder.submit")) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(tr("common.cancel")) } },
    )
}

/** DirectoryPicker in folder mode, as a full-height sheet. */
@OptIn(ExperimentalMaterial3Api::class, androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ServerFolderPicker(state: BulkImportUiState, vm: BulkImportViewModel, addKey: () -> Unit) {
    val p = state.picker
    val f = p.folder
    ModalBottomSheet(onDismissRequest = vm::closePicker, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp).navigationBarsPadding().testTag("serverPicker"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("upload.bulk.pickerTitle"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                IconButton(onClick = { vm.browse("~") }) { Icon(Icons.Outlined.Home, tr("layoutCommon.directoryPicker.goHome")) }
                IconButton(onClick = { f?.let { vm.browse(it.path) } }) { Icon(Icons.Outlined.Refresh, tr("common.refresh")) }
            }
            if (state.recent.isNotEmpty()) {
                Text(tr("layoutCommon.directoryPicker.recentPaths"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    state.recent.forEach { r ->
                        InputChip(
                            selected = false, onClick = { vm.browse(r) },
                            label = { Text(r.trimEnd('/').substringAfterLast('/').ifEmpty { r }) },
                            trailingIcon = { Icon(Icons.Outlined.Close, tr("dialogs.shared.remove"), Modifier.size(16.dp).clickable { vm.forgetRecent(r) }) },
                        )
                    }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { f?.parentPath?.let { vm.browse(it) } }, enabled = f?.parentPath != null) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, tr("layoutCommon.directoryPicker.parentFolder"))
                }
                OutlinedTextField(p.typed, vm::pickerTyped, Modifier.weight(1f), label = { Text(tr("layoutCommon.directoryPicker.path")) }, singleLine = true)
                TextButton(onClick = { vm.browse(p.typed.trim()) }, enabled = p.typed.isNotBlank()) { Text(tr("layoutCommon.directoryPicker.go")) }
            }
            val typedIsOpen = f != null && (p.typed.trim() == state.shown(f.path) || p.typed.trim() == f.path)
            if (f != null && !typedIsOpen) Text(tr("layoutCommon.directoryPicker.openPathFirst"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
            if (state.roots.isNotEmpty()) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.Center) {
                    Text(tr("layoutCommon.directoryPicker.browse"), Modifier.align(Alignment.CenterVertically), style = MaterialTheme.typography.labelMedium)
                    state.roots.forEach { r ->
                        AssistChip(onClick = { vm.browse(r) }, label = { Text(if (r == state.home) tr("messages.paths.home") else state.shown(r)) })
                    }
                }
                Text(tr("layoutCommon.directoryPicker.hiddenFolders"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            SearchField(p.query, vm::pickerQuery, tr("layoutCommon.directoryPicker.searchPlaceholder"))
            p.notFoundShowing?.let { Text(tr("layoutCommon.directoryPicker.notFoundShowingHome", "path" to it), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary) }
            val dirs = f?.directories.orEmpty().filter { p.query.isBlank() || it.name.contains(p.query, ignoreCase = true) }
            Box(Modifier.fillMaxWidth().weight(1f, fill = false)) {
                when {
                    p.loading -> Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(20.dp)); Text(tr("common.loading"), Modifier.padding(start = 8.dp))
                    }
                    p.error != null -> {
                        val e = p.error
                        if (e is GxError.Refused) RefusalNotice(e, addKey) else Text(errorText(e).ifBlank { tr("layoutCommon.directoryPicker.loadFailed") }, color = MaterialTheme.colorScheme.error)
                    }
                    dirs.isEmpty() -> Text(
                        if (p.query.isNotBlank()) tr("layoutCommon.directoryPicker.noMatches") else tr("layoutCommon.directoryPicker.noSubdirectories"),
                        Modifier.padding(vertical = 12.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    else -> LazyColumn(Modifier.fillMaxWidth()) {
                        items(dirs, key = { it.name }) { d ->
                            Row(
                                Modifier.fillMaxWidth().clickable { f?.let { vm.browse(it.path.trimEnd('/') + "/" + d.name) } }.padding(vertical = 10.dp),
                                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                            ) {
                                Icon(Icons.Outlined.Folder, null, tint = MaterialTheme.colorScheme.primary)
                                Column(Modifier.weight(1f)) {
                                    Text(d.name, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    if (d.itemCount >= 0) Text(tr("layoutCommon.directoryPicker.itemCount", "count" to d.itemCount), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                    }
                }
            }
            if (f != null) {
                val summary = tr("layoutCommon.directoryPicker.folderCount", "count" to f.directories.size)
                Text(if (p.query.isBlank()) summary else tr("layoutCommon.directoryPicker.summaryMatching", "summary" to tr("layoutCommon.directoryPicker.folderCount", "count" to dirs.size), "query" to p.query), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Row(Modifier.fillMaxWidth().padding(bottom = 12.dp), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = vm::closePicker) { Text(tr("common.cancel")) }
                Button(onClick = vm::selectPicked, enabled = f != null && !p.loading && p.error == null && typedIsOpen, modifier = Modifier.testTag("selectFolder")) {
                    Text(tr("layoutCommon.directoryPicker.selectNamed", "name" to (f?.path?.trimEnd('/')?.substringAfterLast('/')?.ifEmpty { null } ?: tr("layoutCommon.directoryPicker.root"))))
                }
            }
        }
    }
}
