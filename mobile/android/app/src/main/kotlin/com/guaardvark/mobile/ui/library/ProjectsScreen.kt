package com.guaardvark.mobile.ui.library

import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.jobs.localDate
import com.guaardvark.mobile.ui.jobs.localShortTime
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.MoreVert
import androidx.activity.compose.BackHandler
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.CardDefaults
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.runtime.saveable.rememberSaveable
import com.guaardvark.mobile.ui.common.SelectionAction
import com.guaardvark.mobile.ui.common.SelectionBar
import com.guaardvark.mobile.ui.common.deleteWord
import com.guaardvark.mobile.ui.common.pickable
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.UploadFile
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenu
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ExposedDropdownMenuAnchorType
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.IndexStatus
import com.guaardvark.mobile.net.ProjectDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SavedCopyBar
import com.guaardvark.mobile.ui.common.errorText

data class ProjectsActions(
    val open: (ProjectDto) -> Unit = {},
    val search: (String) -> Unit = {},
    val edit: (ProjectDto?) -> Unit = {},
    val updateForm: (ProjectForm) -> Unit = {},
    val closeForm: () -> Unit = {},
    val save: () -> Unit = {},
    val askDelete: (ProjectDto?) -> Unit = {},
    val confirmDelete: () -> Unit = {},
    val refresh: () -> Unit = {},
    val dismiss: () -> Unit = {},
    val addKey: () -> Unit = {},
    // ProjectDetailPage
    val indexDoc: (FileDto) -> Unit = {},
    val askDocDelete: (FileDto?) -> Unit = {},
    /** The projects or documents picked with a press and hold, deleted after the screen's confirmation. */
    val deleteMany: (List<ProjectDto>) -> Unit = {},
    val deleteDocs: (List<FileDto>) -> Unit = {},
    val confirmDocDelete: () -> Unit = {},
    val upload: () -> Unit = {},
    val dismissTransfer: (String) -> Unit = {},
    val openWeb: () -> Unit = {},
)

@Composable
fun ProjectsScreen(onOpen: (Int) -> Unit, onAddKey: (String) -> Unit, vm: ProjectsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    ProjectsContent(state, refreshing = refreshing, actions = ProjectsActions(
        open = { onOpen(it.id) }, search = vm::setSearch, edit = vm::edit, updateForm = vm::updateForm, closeForm = vm::closeForm,
        save = { vm.save() }, askDelete = vm::askDelete, confirmDelete = { vm.confirmDelete() }, refresh = { vm.pull() },
        deleteMany = { vm.deleteMany(it) },
        dismiss = vm::dismiss, addKey = { state.machine?.let { onAddKey(it.id) } },
    ))
}

@Composable
private fun Feedback(state: ProjectsUiState, actions: ProjectsActions) {
    state.savedAt?.let { SavedCopyBar(it, actions.refresh) }
    state.error?.let { e ->
        Column(Modifier.padding(8.dp)) {
            if (e is GxError.Refused) RefusalNotice(e, actions.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error)
            TextButton(onClick = actions.dismiss) { Text(tr("common.dismiss")) }
        }
    }
    state.message?.let { m ->
        Row(Modifier.padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(msgText(m), Modifier.weight(1f).testTag("projectsMessage"), color = if (m.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            TextButton(onClick = actions.dismiss) { Text(tr("common.dismiss")) }
        }
    }
}

/** ProjectsPage for a phone: search, the list with counts, add, edit and delete. */
@Composable
fun ProjectsContent(state: ProjectsUiState, actions: ProjectsActions, refreshing: Boolean = false) {
    // Press and hold picks projects; Delete in the bar removes every picked one after one question.
    var picked by rememberSaveable { mutableStateOf(emptySet<Int>()) }
    val pickedNow = state.shown.filter { it.id in picked }
    var confirmMany by remember { mutableStateOf<List<ProjectDto>?>(null) }
    BackHandler(enabled = pickedNow.isNotEmpty()) { picked = emptySet() }
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            if (pickedNow.isNotEmpty()) {
                SelectionBar(pickedNow.size, { picked = emptySet() }, { picked = state.shown.map { it.id }.toSet() }.takeIf { pickedNow.size < state.shown.size }) {
                    SelectionAction(deleteWord(), "deletePickedProjects", danger = true) { confirmMany = pickedNow }
                }
            } else Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                SearchField(state.search, actions.search, tr("files.browser.search"), Modifier.weight(1f).testTag("projectSearch"))
                IconButton(onClick = actions.refresh) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
            }
            Feedback(state, actions)
            if (state.loading && !refreshing && state.projects.isEmpty()) CircularProgressIndicator(Modifier.padding(16.dp))
            RefreshBox(refreshing, actions.refresh, Modifier.weight(1f)) {
            LazyColumn(Modifier.fillMaxSize().testTag("projectList"), contentPadding = PaddingValues(start = 8.dp, end = 8.dp, top = 4.dp, bottom = 88.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (!state.loading && state.projects.isEmpty() && state.error == null) item {
                    Column(Modifier.padding(16.dp)) {
                        Text(tr("projects.list.emptyTitle"), style = MaterialTheme.typography.titleMedium)
                        Text(tr("projects.list.emptyDescription"))
                    }
                }
                items(state.shown, key = { it.id }) { p ->
                    ProjectCard(p, actions, p.id in picked, pickedNow.isNotEmpty()) { picked = if (p.id in picked) picked - p.id else picked + p.id }
                }
            }
            }
            if (state.projects.isNotEmpty()) Text(tr("projects.list.total", "total" to state.projects.size), Modifier.padding(8.dp), style = MaterialTheme.typography.labelSmall)
        }
        ExtendedFloatingActionButton(onClick = { actions.edit(null) }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp).testTag("addProject"),
            icon = { Icon(Icons.Default.Add, null) }, text = { Text(tr("projects.list.addProject")) })
    }
    state.form?.let { ProjectFormDialog(it, state, actions) }
    confirmMany?.let { many ->
        AlertDialog(
            onDismissRequest = { confirmMany = null },
            title = { Text(tr("projects.list.deleteTitle")) },
            text = {
                Text(if (many.size == 1) tr("projects.list.deleteConfirm", "name" to many.first().name)
                else pluralStringResource(R.plurals.projects_delete_body, many.size, many.size))
            },
            confirmButton = {
                Button(onClick = { actions.deleteMany(many); picked = emptySet(); confirmMany = null }, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                    modifier = Modifier.testTag("confirmProjectsDelete")) { Text(tr("projects.list.delete")) }
            },
            dismissButton = { TextButton(onClick = { confirmMany = null }) { Text(tr("projects.list.cancel")) } },
        )
    }
    state.confirmDelete?.let { p ->
        AlertDialog(
            onDismissRequest = { actions.askDelete(null) },
            title = { Text(tr("projects.list.deleteTitle")) },
            text = { Text(if (state.project != null) tr("projects.detail.deleteConfirm", "name" to p.name, "id" to p.id) else tr("projects.list.deleteConfirm", "name" to p.name)) },
            confirmButton = {
                Button(onClick = actions.confirmDelete, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                    modifier = Modifier.testTag("confirmProjectDelete")) { Text(tr("projects.list.delete")) }
            },
            dismissButton = { TextButton(onClick = { actions.askDelete(null) }) { Text(tr("projects.list.cancel")) } },
        )
    }
}

@Composable
private fun ProjectCard(p: ProjectDto, actions: ProjectsActions, picked: Boolean, picking: Boolean, onToggle: () -> Unit) {
    Card(Modifier.fillMaxWidth().clip(CardDefaults.shape).pickable(picked, picking, onOpen = { actions.open(p) }, onToggle = onToggle).testTag("project-${p.id}"),
        colors = if (picked) CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer) else CardDefaults.cardColors()) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(p.name, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (!picking) IconButton(onClick = { actions.edit(p) }) { Icon(Icons.Default.Edit, tr("projects.list.editProject")) }
            }
            p.client?.let { Text(tr("projects.list.client", "name" to it.name), style = MaterialTheme.typography.labelMedium) }
            Text(p.description?.takeIf { it.isNotBlank() } ?: tr("projects.list.noDescriptionAvailable"), style = MaterialTheme.typography.bodySmall,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(tr("projects.list.docsCount", "count" to p.documentCount), style = MaterialTheme.typography.labelSmall)
                Text(tr("projects.list.sitesCount", "count" to p.websiteCount), style = MaterialTheme.typography.labelSmall)
                Text(tr("projects.list.tasksCount", "count" to p.taskCount), style = MaterialTheme.typography.labelSmall)
                Text(tr("projects.list.videosCount", "count" to p.videoCount), style = MaterialTheme.typography.labelSmall)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ProjectFormDialog(f: ProjectForm, state: ProjectsUiState, actions: ProjectsActions) {
    AlertDialog(
        onDismissRequest = { if (!f.saving) actions.closeForm() },
        title = { Text(if (f.id != null) tr("projects.list.editTitle") else tr("projects.list.addTitle")) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(f.name, { actions.updateForm(f.copy(name = it)) }, Modifier.fillMaxWidth().testTag("projectName"),
                    label = { Text(tr("projects.list.nameLabel")) }, singleLine = true, enabled = !f.saving)
                var open by remember { mutableStateOf(false) }
                val matches = state.clients.filter { f.client.isBlank() || it.name.contains(f.client, ignoreCase = true) }
                ExposedDropdownMenuBox(open && matches.isNotEmpty(), { open = it }) {
                    OutlinedTextField(f.client, { actions.updateForm(f.copy(client = it)); open = true },
                        Modifier.fillMaxWidth().menuAnchor(ExposedDropdownMenuAnchorType.PrimaryEditable).testTag("projectClient"),
                        label = { Text(tr("projects.list.clientLabel")) }, supportingText = { Text(tr("projects.list.clientHelp")) },
                        trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(open) }, singleLine = true, enabled = !f.saving)
                    ExposedDropdownMenu(open && matches.isNotEmpty(), { open = false }) {
                        matches.forEach { c -> DropdownMenuItem(text = { Text(c.name) }, onClick = { actions.updateForm(f.copy(client = c.name)); open = false }) }
                    }
                }
                OutlinedTextField(f.description, { actions.updateForm(f.copy(description = it)) }, Modifier.fillMaxWidth(),
                    label = { Text(tr("projects.list.descriptionLabel")) }, minLines = 3, enabled = !f.saving)
            }
        },
        confirmButton = {
            Button(onClick = actions.save, enabled = !f.saving && f.name.isNotBlank() && f.client.isNotBlank(), modifier = Modifier.testTag("saveProject")) {
                if (f.saving) CircularProgressIndicator(Modifier.width(20.dp)) else Text(tr("projects.list.save"))
            }
        },
        dismissButton = { TextButton(onClick = actions.closeForm, enabled = !f.saving) { Text(tr("projects.list.cancel")) } },
    )
}

@Composable
fun ProjectDetailScreen(onAddKey: (String) -> Unit, onOpenWeb: (String) -> Unit, onDeleted: () -> Unit, vm: ProjectsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) vm.upload(uris.map { describe(context, it) })
    }
    LaunchedEffect(state.deleted) { if (state.deleted) onDeleted() }
    ProjectDetailContent(state, refreshing = refreshing, actions = ProjectsActions(
        edit = vm::edit, updateForm = vm::updateForm, closeForm = vm::closeForm, save = { vm.save() },
        askDelete = vm::askDelete, confirmDelete = { vm.confirmDelete() }, refresh = { vm.pull() }, dismiss = vm::dismiss,
        addKey = { state.machine?.let { onAddKey(it.id) } }, indexDoc = { vm.indexDoc(it) }, askDocDelete = vm::askDocDelete,
        confirmDocDelete = { vm.confirmDocDelete() }, upload = { picker.launch(arrayOf("*/*")) }, dismissTransfer = vm::dismissTransfer,
        deleteDocs = { vm.deleteDocs(it) },
        openWeb = { state.project?.let { onOpenWeb("/projects/${it.id}") } },
    ))
}

/**
 * ProjectDetailPage for a phone: the project, its documents with index and delete
 * (the page's own confirmations), uploading into it, and the web UI for the
 * tasks, websites, rules and videos tabs.
 */
@Composable
fun ProjectDetailContent(state: ProjectsUiState, actions: ProjectsActions, refreshing: Boolean = false) {
    val p = state.project
    var picked by rememberSaveable { mutableStateOf(emptySet<String>()) }
    val pickedDocs = state.documents.filter { it.id.toString() in picked }
    var confirmDocs by remember { mutableStateOf<List<FileDto>?>(null) }
    BackHandler(enabled = pickedDocs.isNotEmpty()) { picked = emptySet() }
    Box(Modifier.fillMaxSize()) {
        RefreshBox(refreshing, actions.refresh, Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize().testTag("projectDetail"), contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 88.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)) {
            item { Feedback(state, actions) }
            if (p == null) {
                item { if (state.loading && !refreshing) CircularProgressIndicator() else if (state.error == null) Text(tr("projects.detail.notFound")) }
            } else {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(p.name, Modifier.weight(1f), style = MaterialTheme.typography.headlineSmall)
                            IconButton(onClick = { actions.edit(p) }) { Icon(Icons.Default.Edit, tr("projects.list.editProject")) }
                            Box {
                                var menu by remember { mutableStateOf(false) }
                                IconButton(onClick = { menu = true }, modifier = Modifier.testTag("projectMenu")) { Icon(Icons.Default.MoreVert, tr("common.open")) }
                                DropdownMenu(menu, { menu = false }) {
                                    DropdownMenuItem({ Text(tr("projects.detail.delete"), color = MaterialTheme.colorScheme.error) }, { menu = false; actions.askDelete(p) },
                                        modifier = Modifier.testTag("deleteThisProject"))
                                }
                            }
                        }
                        Text(tr("projects.detail.header", "client" to (p.client?.name ?: tr("projects.detail.notAvailable")), "id" to p.id,
                            "created" to (p.createdAt?.let(::localDate) ?: tr("projects.detail.notAvailable"))), style = MaterialTheme.typography.labelMedium)
                        p.rootPath?.let { Text(tr("projects.detail.folder", "path" to it), style = MaterialTheme.typography.labelSmall) }
                        p.description?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                        OutlinedButton(onClick = actions.openWeb) { Text(stringResource(R.string.project_more_in_web)) }
                        HorizontalDivider(Modifier.padding(vertical = 4.dp))
                        if (pickedDocs.isNotEmpty()) {
                            SelectionBar(pickedDocs.size, { picked = emptySet() }, { picked = state.documents.map { it.id.toString() }.toSet() }.takeIf { pickedDocs.size < state.documents.size }) {
                                SelectionAction(deleteWord(), "deletePickedDocs", danger = true) { confirmDocs = pickedDocs }
                            }
                        } else Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(tr("projects.detail.tabs.documents"), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                            IconButton(onClick = actions.refresh) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
                        }
                        Transfers(state.transfers, actions.dismissTransfer)
                    }
                }
                if (state.docsLoading && !refreshing && state.documents.isEmpty()) item { CircularProgressIndicator() }
                if (!state.docsLoading && state.documents.isEmpty()) item { Text(tr("projects.detail.noDocs"), style = MaterialTheme.typography.bodyMedium) }
                items(state.documents, key = { it.id.toString() }) { d ->
                    val k = d.id.toString()
                    ProjectDocRow(d, actions, k in picked, pickedDocs.isNotEmpty()) { picked = if (k in picked) picked - k else picked + k }
                }
            }
        }
        }
        if (p != null) ExtendedFloatingActionButton(onClick = actions.upload, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp).testTag("uploadToProject"),
            icon = { Icon(Icons.Default.UploadFile, null) }, text = { Text(tr("documents.page.importFiles")) })
    }
    state.form?.let { ProjectFormDialog(it, state, actions) }
    state.confirmDelete?.let { pr ->
        AlertDialog(
            onDismissRequest = { actions.askDelete(null) },
            text = { Text(tr("projects.detail.deleteConfirm", "name" to pr.name, "id" to pr.id)) },
            confirmButton = {
                Button(onClick = actions.confirmDelete, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                    modifier = Modifier.testTag("confirmProjectDelete")) { Text(tr("projects.detail.delete")) }
            },
            dismissButton = { TextButton(onClick = { actions.askDelete(null) }) { Text(tr("projects.list.cancel")) } },
        )
    }
    confirmDocs?.let { many ->
        AlertDialog(
            onDismissRequest = { confirmDocs = null },
            text = {
                Text(if (many.size == 1) tr("projects.detail.docDeleteConfirm", "filename" to many.first().filename, "id" to (many.first().intId ?: 0))
                else pluralStringResource(R.plurals.docs_delete_body, many.size, many.size))
            },
            confirmButton = {
                Button(onClick = { actions.deleteDocs(many); picked = emptySet(); confirmDocs = null }, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                    modifier = Modifier.testTag("confirmDocsDelete")) { Text(tr("common.delete")) }
            },
            dismissButton = { TextButton(onClick = { confirmDocs = null }) { Text(tr("common.cancel")) } },
        )
    }
    state.confirmDocDelete?.let { d ->
        AlertDialog(
            onDismissRequest = { actions.askDocDelete(null) },
            text = { Text(tr("projects.detail.docDeleteConfirm", "filename" to d.filename, "id" to (d.intId ?: 0))) },
            confirmButton = {
                Button(onClick = actions.confirmDocDelete, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                    modifier = Modifier.testTag("confirmDocDelete")) { Text(tr("common.delete")) }
            },
            dismissButton = { TextButton(onClick = { actions.askDocDelete(null) }) { Text(tr("common.cancel")) } },
        )
    }
}

@Composable
private fun ProjectDocRow(d: FileDto, actions: ProjectsActions, picked: Boolean, picking: Boolean, onToggle: () -> Unit) {
    // A tap on a document, when none is picked, does nothing more than its buttons; a press and hold picks it.
    Card(Modifier.fillMaxWidth().clip(CardDefaults.shape).pickable(picked, picking, onOpen = {}, onToggle = onToggle).testTag("projectDoc-${d.filename}"),
        colors = if (picked) CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer) else CardDefaults.cardColors()) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IndexDot(d.indexStatus)
            Spacer(Modifier.width(8.dp))
            Column(Modifier.weight(1f)) {
                Text(d.filename, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(listOfNotNull(d.indexStatus ?: tr("projects.detail.notAvailable"), d.uploadedAt?.let(::localShortTime)).joinToString(" · "),
                    style = MaterialTheme.typography.labelSmall)
                d.errorMessage?.takeIf { d.indexStatus == IndexStatus.ERROR }?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            }
            OutlinedButton(onClick = { actions.indexDoc(d) }, enabled = d.indexStatus != "INDEXING", modifier = Modifier.testTag("indexDoc-${d.filename}")) {
                if (d.indexStatus == "INDEXING") CircularProgressIndicator(Modifier.width(16.dp)) else Text(tr("projects.detail.index"))
            }
        }
    }
}
