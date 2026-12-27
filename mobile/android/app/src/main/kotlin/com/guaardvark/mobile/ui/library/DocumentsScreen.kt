package com.guaardvark.mobile.ui.library

import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.common.sideScroll
import com.guaardvark.mobile.ui.jobs.localShortTime
import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.combinedClickable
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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.InsertDriveFile
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.AudioFile
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Code
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Image
import androidx.compose.material.icons.filled.Movie
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.UploadFile
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.hilt.navigation.compose.hiltViewModel
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.FolderDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.IndexStatus
import com.guaardvark.mobile.net.kindOf
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SavedCopyBar
import com.guaardvark.mobile.ui.common.errorText

data class DocumentsActions(
    val open: (FolderDto) -> Unit = {},
    val crumb: (String) -> Unit = {},
    val search: (String) -> Unit = {},
    val toggle: (String) -> Unit = {},
    val clearSelection: () -> Unit = {},
    val detail: (FileDto?) -> Unit = {},
    val askDelete: (List<String>) -> Unit = {},
    val cancelDelete: () -> Unit = {},
    val confirmDelete: () -> Unit = {},
    val index: (List<String>) -> Unit = {},
    val import: () -> Unit = {},
    val openFile: (FileDto) -> Unit = {},
    val share: (FileDto) -> Unit = {},
    val save: (FileDto) -> Unit = {},
    val refresh: () -> Unit = {},
    val dismiss: () -> Unit = {},
    val dismissTransfer: (String) -> Unit = {},
    val openWeb: () -> Unit = {},
    val addKey: () -> Unit = {},
)

@Composable
fun DocumentsScreen(onAddKey: (String) -> Unit, onOpenWeb: () -> Unit, vm: DocumentsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val effect by vm.effects.collectAsStateWithLifecycle()
    val context = LocalContext.current
    var noApp by remember { mutableStateOf(false) }
    LaunchedEffect(effect) {
        (effect as? DocumentsEffect.Launch)?.let {
            try { context.startActivity(it.intent) } catch (_: ActivityNotFoundException) { noApp = true }
            vm.consumeEffect()
        }
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) vm.upload(uris.map { describe(context, it) })
    }
    val save = rememberSaveWithPermission { f: FileDto -> vm.saveFile(f) }
    DocumentsContent(state, refreshing = refreshing, actions = DocumentsActions(
        open = vm::open, crumb = { vm.load(it) }, search = vm::setSearch, toggle = vm::toggle, clearSelection = vm::clearSelection,
        detail = vm::showDetail, askDelete = vm::askDelete, cancelDelete = vm::cancelDelete, confirmDelete = { vm.confirmDelete() },
        index = { vm.index(it) }, import = { picker.launch(arrayOf("*/*")) }, openFile = { vm.openFile(it) }, share = { vm.shareFile(it) },
        save = save, refresh = { vm.pull() }, dismiss = vm::dismiss, dismissTransfer = vm::dismissTransfer, openWeb = onOpenWeb,
        addKey = { state.machine?.let { onAddKey(it.id) } },
    ))
    if (noApp) {
        AlertDialog(onDismissRequest = { noApp = false }, text = { Text(stringResource(R.string.no_app_to_open)) },
            confirmButton = { TextButton(onClick = { noApp = false }) { Text(tr("common.ok")) } })
    }
}

/**
 * Saving into shared storage needs WRITE_EXTERNAL_STORAGE below Android 10 (MediaStore
 * needs nothing from 10 on); asks for it first there.
 */
@Composable
fun <T> rememberSaveWithPermission(save: (T) -> Unit): (T) -> Unit {
    val context = LocalContext.current
    var pending by remember { mutableStateOf<T?>(null) }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        pending?.let { if (granted) save(it) }
        pending = null
    }
    return { item ->
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q && !hasLegacyWrite(context)) {
            pending = item
            ask.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE)
        } else {
            save(item)
        }
    }
}

private fun hasLegacyWrite(context: Context) =
    ContextCompat.checkSelfPermission(context, Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED

/** The Files page for a phone, stateless. */
@Composable
fun DocumentsContent(state: DocumentsUiState, actions: DocumentsActions, refreshing: Boolean = false) {
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Row(Modifier.weight(1f).sideScroll().testTag("crumbs"), verticalAlignment = Alignment.CenterVertically) {
                    state.crumbs.forEachIndexed { i, c ->
                        if (i > 0) Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null)
                        TextButton(onClick = { actions.crumb(c.path) }, enabled = i < state.crumbs.lastIndex || state.results != null) {
                            Text(if (c.path == "/") tr("documents.rootFolderName") else c.name, maxLines = 1)
                        }
                    }
                }
                IconButton(onClick = actions.refresh) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
                IconButton(onClick = actions.openWeb, modifier = Modifier.testTag("docsOpenWeb")) {
                    Icon(Icons.AutoMirrored.Filled.OpenInNew, stringResource(R.string.files_more_in_web))
                }
            }
            SearchField(state.search, actions.search, tr("documents.page.search"), Modifier.padding(horizontal = 12.dp, vertical = 6.dp).testTag("docSearch"))
            if (state.selected.isNotEmpty()) SelectionBar(state.selected, actions)
            Transfers(state.transfers, actions.dismissTransfer)
            state.savedAt?.let { SavedCopyBar(it, { actions.refresh() }) }
            state.error?.let { e ->
                Column(Modifier.padding(8.dp)) {
                    if (e is GxError.Refused) RefusalNotice(e, actions.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error)
                    TextButton(onClick = actions.dismiss) { Text(tr("common.dismiss")) }
                }
            }
            state.message?.let { m ->
                Row(Modifier.padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(msgText(m), Modifier.weight(1f).testTag("docMessage"), color = if (m.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                    TextButton(onClick = actions.dismiss) { Text(tr("common.dismiss")) }
                }
            }
            if (state.loading && !refreshing && state.folders.isEmpty() && state.files.isEmpty()) CircularProgressIndicator(Modifier.padding(16.dp))
            RefreshBox(refreshing, actions.refresh, Modifier.weight(1f)) {
            LazyColumn(Modifier.fillMaxSize().testTag("docList"), contentPadding = PaddingValues(start = 8.dp, end = 8.dp, top = 4.dp, bottom = 88.dp),
                verticalArrangement = Arrangement.spacedBy(2.dp)) {
                if (!state.loading && state.shownFolders.isEmpty() && state.shownFiles.isEmpty() && state.error == null) item {
                    Text(if (state.results != null) stringResource(R.string.search_no_results) else tr("documents.folder.empty"), Modifier.padding(16.dp))
                }
                items(state.shownFolders, key = { "f" + it.id.toString() }) { f -> FolderRow(f, state.selected, actions) }
                items(state.shownFiles, key = { "d" + it.id.toString() }) { f -> FileRow(f, state.selected, actions) }
            }
            }
        }
        ExtendedFloatingActionButton(
            onClick = actions.import, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp).testTag("importFiles"),
            icon = { Icon(Icons.Default.UploadFile, null) }, text = { Text(tr("documents.page.importFiles")) },
        )
    }
    state.detail?.let { FileDetail(it, actions) }
    state.confirmDelete?.let { keys ->
        AlertDialog(
            onDismissRequest = actions.cancelDelete,
            title = { Text(tr("documents.delete.confirmTitle")) },
            text = { Text(tr("documents.delete.confirmBody", "count" to keys.size)) },
            confirmButton = {
                Button(onClick = actions.confirmDelete,
                    modifier = Modifier.testTag("confirmDelete")) { Text(tr("documents.delete.confirm")) }
            },
            dismissButton = { TextButton(onClick = actions.cancelDelete) { Text(tr("documents.actions.cancel")) } },
        )
    }
}

@Composable
private fun SelectionBar(selected: Set<String>, actions: DocumentsActions) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp).testTag("selectionBar"), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(tr("documents.page.itemCount", "count" to selected.size), Modifier.weight(1f))
        OutlinedButton(onClick = { actions.index(selected.toList()) }) { Text(tr("documents.contextMenu.index")) }
        OutlinedButton(onClick = { actions.askDelete(selected.toList()) }) { Text(tr("documents.contextMenu.delete")) }
        TextButton(onClick = actions.clearSelection) { Text(tr("common.cancel")) }
    }
}

@Composable
fun Transfers(transfers: List<Transfer>, dismiss: (String) -> Unit) {
    if (transfers.isEmpty()) return
    Column(Modifier.padding(horizontal = 12.dp, vertical = 4.dp).testTag("transfers"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        if (transfers.any { it.upload && !it.finished }) {
            Text(stringResource(R.string.upload_keep_open), Modifier.testTag("uploadKeepOpen"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        transfers.forEach { t ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(t.name + (t.total?.let { " · ${formatSize(t.done)} / ${formatSize(it)}" } ?: ""), style = MaterialTheme.typography.labelMedium,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                    when {
                        t.failed != null -> {
                            val e = t.failed
                            if (e is GxError.Refused) RefusalNotice(e, null) else Text(errorText(e), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                        }
                        t.finished -> Icon(Icons.Default.CheckCircle, null, tint = MaterialTheme.colorScheme.primary)
                        else -> t.fraction?.let { LinearProgressIndicator({ it }, Modifier.fillMaxWidth()) } ?: LinearProgressIndicator(Modifier.fillMaxWidth())
                    }
                }
                if (t.failed != null) TextButton(onClick = { dismiss(t.id) }) { Text(tr("common.dismiss")) }
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FolderRow(f: FolderDto, selected: Set<String>, actions: DocumentsActions) {
    val key = folderKey(f)
    val isSel = key in selected
    Card(Modifier.fillMaxWidth().testTag("folder-${f.name}").combinedClickable(
        onClick = { if (f.liveRepo) actions.openWeb() else if (selected.isNotEmpty()) actions.toggle(key) else actions.open(f) },
        onLongClick = { if (!f.liveRepo) actions.toggle(key) },
    )) {
        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(if (f.liveRepo) Icons.Default.Code else if (isSel) Icons.Default.CheckCircle else Icons.Default.Folder, null,
                tint = if (isSel) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(f.name, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val total = f.documentCount
                Text(
                    when {
                        f.liveRepo -> stringResource(R.string.live_repo_read_only)
                        total > 0 && f.indexedDocumentCount >= total -> tr("documents.indexStatus.folderFull", "indexed" to f.indexedDocumentCount, "total" to total)
                        total > 0 -> tr("documents.indexStatus.folderPartial", "indexed" to f.indexedDocumentCount, "total" to total)
                        else -> tr("documents.page.folderItemCount", "count" to f.subfolderCount)
                    },
                    style = MaterialTheme.typography.labelSmall,
                )
            }
        }
    }
}

fun kindIcon(kind: String): ImageVector = when (kind) {
    "image" -> Icons.Default.Image
    "video" -> Icons.Default.Movie
    "audio" -> Icons.Default.AudioFile
    else -> Icons.AutoMirrored.Filled.InsertDriveFile
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FileRow(f: FileDto, selected: Set<String>, actions: DocumentsActions) {
    val key = fileKey(f)
    val isSel = key in selected
    Card(Modifier.fillMaxWidth().testTag("file-${f.filename}").combinedClickable(
        onClick = { if (selected.isNotEmpty() && !f.liveRepo) actions.toggle(key) else actions.detail(f) },
        onLongClick = { if (!f.liveRepo) actions.toggle(key) },
    )) {
        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(if (isSel) Icons.Default.CheckCircle else kindIcon(kindOf(f)), null,
                tint = if (isSel) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(f.filename, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(listOfNotNull(formatSize(f.size).ifEmpty { null }, (f.updatedAt ?: f.uploadedAt)?.let(::localShortTime)).joinToString(" · "),
                    style = MaterialTheme.typography.labelSmall)
            }
            IndexDot(f.indexStatus)
        }
    }
}

/** FilePropertiesModal for a phone: what the file is, its index status and error, and what can be done to it. */
@Composable
private fun FileDetail(f: FileDto, actions: DocumentsActions) {
    AlertDialog(
        onDismissRequest = { actions.detail(null) },
        title = { Text(f.filename, maxLines = 2, overflow = TextOverflow.Ellipsis) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()).heightIn(max = 480.dp).testTag("fileDetail"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(listOfNotNull(f.type?.uppercase(), formatSize(f.size).ifEmpty { null }).joinToString(" · "), style = MaterialTheme.typography.labelMedium)
                f.indexStatus?.let { s ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        IndexDot(s)
                        Spacer(Modifier.width(6.dp))
                        Text(when (s) {
                            IndexStatus.INDEXED -> tr("documents.indexStatus.indexed")
                            "INDEXING" -> tr("documents.indexStatus.indexing")
                            "PENDING" -> tr("documents.indexStatus.pending")
                            IndexStatus.ERROR -> tr("documents.indexStatus.error")
                            else -> s
                        }, Modifier.testTag("detailStatus"))
                    }
                }
                f.errorMessage?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                f.prompt?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                if (f.liveRepo) {
                    Text(stringResource(R.string.live_repo_read_only), style = MaterialTheme.typography.bodySmall)
                } else {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Button(onClick = { actions.openFile(f) }, modifier = Modifier.testTag("openFile")) { Text(tr("documents.contextMenu.open")) }
                        OutlinedButton(onClick = { actions.save(f) }, modifier = Modifier.testTag("saveFile")) { Text(stringResource(R.string.save_to_phone)) }
                        OutlinedButton(onClick = { actions.share(f) }) { Text(stringResource(R.string.share)) }
                        OutlinedButton(onClick = { actions.index(listOf(fileKey(f))) }, enabled = f.indexStatus !in IndexStatus.IN_PROGRESS,
                            modifier = Modifier.testTag("indexFile")) { Text(tr("documents.contextMenu.index")) }
                        OutlinedButton(onClick = { actions.askDelete(listOf(fileKey(f))) }, modifier = Modifier.testTag("deleteFile")) {
                            Text(tr("documents.contextMenu.delete"))
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { actions.detail(null) }) { Text(tr("documents.actions.close")) } },
    )
}
