package com.guaardvark.mobile.ui.workpages

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Sort
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ArrowDownward
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Link
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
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
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil3.compose.AsyncImage
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.ClientFullDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import com.guaardvark.mobile.ui.jobs.localDate

/** ClientActionModal's suggested values, in its words (they are not translated there either). */
private val TARGET_AUDIENCE_OPTIONS = listOf(
    "Small Business Owners", "Enterprise/Corporate", "Individuals/Consumers", "Healthcare Professionals", "Legal Professionals",
    "Property Owners/Real Estate", "Technology Companies", "Non-Profits/Government", "Startups/Entrepreneurs", "Senior Citizens/Retirees",
)
private val USP_OPTIONS = listOf("Years of Experience", "Specialized Expertise", "Award-Winning Service", "Competitive Pricing", "Personalized Approach")
private val CONTENT_GOALS_OPTIONS = listOf(
    "SEO/Organic Traffic", "Lead Generation", "Brand Awareness", "Thought Leadership", "Customer Education",
    "Product/Service Promotion", "Community Building", "Customer Retention", "Conversion Optimization", "Local Market Dominance",
)

/** ClientPage on a phone: one column of client cards, sorting as the table sorts, and its dialogs as sheets. */
@Composable
fun ClientsScreen(onAddKey: (String) -> Unit, vm: ClientsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val machine by vm.machine.collectAsStateWithLifecycle()
    val media = rememberMachineMedia(machine?.id, vm.clientFor(machine))
    val addKey = { machine?.id?.let(onAddKey); Unit }
    CompositionLocalProvider(LocalMachineMedia provides media) {
        Box(Modifier.fillMaxSize().testTag("clients")) {
            Column(Modifier.fillMaxSize()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    SearchField(state.search, vm::setSearch, tr("files.browser.search"), Modifier.weight(1f))
                    SortMenu(state, vm::sortBy)
                    IconButton(onClick = { vm.pull() }) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
                }
                RefreshBox(refreshing, { vm.pull() }, Modifier.weight(1f)) {
                    LazyColumn(
                        Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 8.dp, end = 8.dp, top = 4.dp, bottom = 88.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        item { PageFeedback(state.message, state.error, vm::dismiss, addKey) }
                        when {
                            state.loading && !refreshing && state.clients.isEmpty() -> item { LoadingRow(tr("clients.page.loading")) }
                            !state.loading && state.clients.isEmpty() && state.error == null -> item { EmptyCard(tr("clients.page.empty")) }
                            else -> items(state.shown, key = { it.id }) { c ->
                                ClientCard(c, onOpen = { vm.edit(c) }, onLinks = { vm.openLinks(c) }, onDelete = { vm.askDelete(c) })
                            }
                        }
                        if (state.clients.isNotEmpty()) item {
                            Text(tr("clients.page.total", "total" to state.clients.size), Modifier.padding(8.dp), style = MaterialTheme.typography.labelSmall)
                        }
                    }
                }
            }
            ExtendedFloatingActionButton(
                onClick = { vm.edit(null) }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp).testTag("newClient"),
                icon = { Icon(Icons.Default.Add, null) }, text = { Text(tr("clients.page.new")) },
            )
        }
        state.form?.let { ClientFormSheet(it, state.clients, vm) }
        state.links?.let { LinksSheet(it, vm) }
        state.confirmDelete?.let { c ->
            ConfirmDialog(
                text = tr("clients.page.deleteConfirm", "name" to c.name, "id" to c.id),
                confirmLabel = tr("dialogs.shared.delete"),
                onConfirm = { vm.confirmDelete() }, onDismiss = { vm.askDelete(null) },
                dismissLabel = tr("dialogs.shared.cancel"),
            )
        }
    }
}

@Composable
private fun SortMenu(state: ClientsUiState, onSort: (ClientSort) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { open = true }) { Icon(Icons.AutoMirrored.Filled.Sort, null) }
        DropdownMenu(open, { open = false }) {
            listOf(
                ClientSort.NAME to "clients.page.columns.name", ClientSort.EMAIL to "clients.page.columns.email",
                ClientSort.PROJECTS to "clients.page.columns.projects", ClientSort.UPDATED to "clients.page.columns.updated",
            ).forEach { (s, key) ->
                DropdownMenuItem(
                    text = { Text(tr(key)) }, onClick = { onSort(s); open = false },
                    trailingIcon = if (state.sort == s) { { Icon(if (state.ascending) Icons.Default.ArrowUpward else Icons.Default.ArrowDownward, null) } } else null,
                )
            }
        }
    }
}

@Composable
private fun Logo(url: String?, alt: String, size: Int) {
    val media = LocalMachineMedia.current
    val loader = media.loader
    if (url == null || loader == null) return
    AsyncImage(
        model = media.model(url), contentDescription = alt, imageLoader = loader, contentScale = ContentScale.Fit,
        modifier = Modifier.size(size.dp).clip(RoundedCornerShape(6.dp)),
    )
}

@Composable
private fun ClientCard(c: ClientFullDto, onOpen: () -> Unit, onLinks: () -> Unit, onDelete: () -> Unit) {
    val na = tr("clients.page.notAvailable")
    Card(Modifier.fillMaxWidth().clickable(onClick = onOpen).testTag("client-${c.id}")) {
        Row(Modifier.padding(start = 14.dp, top = 12.dp, end = 4.dp, bottom = 4.dp)) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(c.name, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(tr("clients.page.email", "email" to (c.email ?: na)), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(tr("clients.page.phone", "phone" to (c.phone ?: na)), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text(
                    c.notes?.takeIf { it.isNotBlank() } ?: tr("clients.page.noNotes"), style = MaterialTheme.typography.bodySmall,
                    fontStyle = if (c.notes.isNullOrBlank()) FontStyle.Italic else FontStyle.Normal,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
                Text(tr("clients.page.projects", "projects" to (c.projectCount ?: na)), style = MaterialTheme.typography.bodyMedium)
                c.updatedAt?.let { Text("${tr("clients.page.columns.updated")}: ${localDate(it)}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                Row {
                    TextButton(onClick = onLinks) {
                        Icon(Icons.Default.Link, null, Modifier.size(18.dp)); Spacer(Modifier.size(4.dp)); Text(tr("clients.page.linkProjects"))
                    }
                    TextButton(onClick = onDelete, modifier = Modifier.testTag("deleteClient-${c.id}")) {
                        Text(tr("clients.page.deleteClient"), color = MaterialTheme.colorScheme.error)
                    }
                }
            }
            Box(Modifier.padding(end = 10.dp)) { Logo(c.logoUrl, c.name, 56) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ClientFormSheet(f: ClientForm, clients: List<ClientFullDto>, vm: ClientsViewModel) {
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri -> uri?.let { vm.updateForm(f.copy(newLogo = it)) } }
    var ragOpen by rememberSaveable { mutableStateOf(false) }
    val on = !f.saving
    ModalBottomSheet(onDismissRequest = vm::closeForm, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).imePadding().navigationBarsPadding().padding(horizontal = 20.dp, vertical = 4.dp).testTag("clientForm"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                if (f.id != null) tr("dialogs.clientAction.editTitle", "name" to (f.originalName ?: tr("dialogs.clientAction.idFallback", "id" to f.id)))
                else tr("dialogs.clientAction.addTitle"),
                Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge,
            )
            f.errorKey?.let { Text(tr(it), color = MaterialTheme.colorScheme.error) }
            OutlinedTextField(
                f.name, { vm.updateForm(f.copy(name = it)) }, Modifier.fillMaxWidth().testTag("clientName"),
                label = { Text(tr("dialogs.clientAction.clientName") + " *") }, singleLine = true, enabled = on,
                isError = f.errorKey != null && f.name.isBlank(),
                supportingText = if (f.errorKey != null && f.name.isBlank()) { { Text(tr("dialogs.clientAction.nameEmpty")) } } else null,
            )
            OutlinedTextField(
                f.email, { vm.updateForm(f.copy(email = it)) }, Modifier.fillMaxWidth(), label = { Text(tr("dialogs.clientAction.email")) },
                supportingText = { Text(if (f.emailInvalid) tr("dialogs.clientAction.invalidEmail") else tr("dialogs.clientAction.emailHelp")) },
                isError = f.emailInvalid, singleLine = true, enabled = on, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
            )
            OutlinedTextField(
                f.phone, { vm.updateForm(f.copy(phone = it)) }, Modifier.fillMaxWidth(), label = { Text(tr("dialogs.clientAction.phone")) },
                supportingText = { Text(tr("dialogs.clientAction.phoneHelp")) }, singleLine = true, enabled = on,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone),
            )
            OutlinedTextField(
                f.location, { vm.updateForm(f.copy(location = it)) }, Modifier.fillMaxWidth(), label = { Text(tr("dialogs.clientAction.location")) },
                placeholder = { Text(tr("dialogs.clientAction.locationPlaceholder")) }, supportingText = { Text(tr("dialogs.clientAction.locationHelp")) },
                singleLine = true, enabled = on,
            )
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Box(
                    Modifier.size(88.dp).border(1.dp, MaterialTheme.colorScheme.outlineVariant, RoundedCornerShape(8.dp))
                        .clickable(enabled = on) { picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
                    contentAlignment = Alignment.Center,
                ) {
                    if (f.newLogo != null) AsyncImage(model = f.newLogo, contentDescription = tr("dialogs.clientAction.logoPreview"), modifier = Modifier.size(84.dp))
                    else Logo(f.logoUrl, tr("dialogs.clientAction.logoPreview"), 84)
                }
                OutlinedButton(onClick = { picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }, enabled = on) {
                    Text(tr("dialogs.clientAction.uploadLogo"))
                }
            }
            OutlinedTextField(
                f.notes, { vm.updateForm(f.copy(notes = it)) }, Modifier.fillMaxWidth(), label = { Text(tr("dialogs.clientAction.notes")) },
                supportingText = { Text(tr("dialogs.clientAction.notesHelp")) }, minLines = 3, enabled = on,
            )
            HorizontalDivider()
            Row(Modifier.fillMaxWidth().clickable { ragOpen = !ragOpen }.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(tr("dialogs.clientAction.ragSection"), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                Icon(if (ragOpen) Icons.Default.ExpandLess else Icons.Default.ExpandMore, null)
            }
            if (ragOpen) {
                ChipListField(tr("dialogs.clientAction.addIndustry"), f.industry, { vm.updateForm(f.copy(industry = it)) },
                    placeholder = tr("dialogs.clientAction.industryPlaceholder"), help = tr("dialogs.clientAction.industryHelp"), enabled = on)
                ChipListField(tr("dialogs.clientAction.addLocation"), f.geographicCoverage, { vm.updateForm(f.copy(geographicCoverage = it)) },
                    placeholder = tr("dialogs.clientAction.geoPlaceholder"), help = tr("dialogs.clientAction.geoHelp"), enabled = on)
                ChipListField(tr("dialogs.clientAction.targetAudience"), f.targetAudience, { vm.updateForm(f.copy(targetAudience = it)) },
                    placeholder = tr("dialogs.clientAction.audiencePlaceholder"), help = tr("dialogs.clientAction.audienceHelp"),
                    suggestions = TARGET_AUDIENCE_OPTIONS, enabled = on)
                ChipListField(tr("dialogs.clientAction.usps"), f.uniqueSellingPoints, { vm.updateForm(f.copy(uniqueSellingPoints = it)) },
                    placeholder = tr("dialogs.clientAction.uspPlaceholder"), help = tr("dialogs.clientAction.uspHelp"), suggestions = USP_OPTIONS, enabled = on)
                ChipListField(tr("dialogs.clientAction.contentGoals"), f.contentGoals, { vm.updateForm(f.copy(contentGoals = it)) },
                    placeholder = tr("dialogs.clientAction.goalsPlaceholder"), help = tr("dialogs.clientAction.goalsHelp"),
                    suggestions = CONTENT_GOALS_OPTIONS, enabled = on)
                OutlinedTextField(
                    f.brandVoiceExamples, { vm.updateForm(f.copy(brandVoiceExamples = it)) }, Modifier.fillMaxWidth(),
                    label = { Text(tr("dialogs.clientAction.brandVoice")) }, placeholder = { Text(tr("dialogs.clientAction.brandVoicePlaceholder")) },
                    supportingText = { Text(tr("dialogs.clientAction.brandVoiceHelp")) }, minLines = 3, enabled = on,
                )
                OutlinedTextField(
                    f.regulatoryConstraints, { vm.updateForm(f.copy(regulatoryConstraints = it)) }, Modifier.fillMaxWidth(),
                    label = { Text(tr("dialogs.clientAction.regulatory")) }, placeholder = { Text(tr("dialogs.clientAction.regulatoryPlaceholder")) },
                    supportingText = { Text(tr("dialogs.clientAction.regulatoryHelp")) }, minLines = 2, enabled = on,
                )
                ChipListField(tr("dialogs.clientAction.addKeyword"), f.keywords, { vm.updateForm(f.copy(keywords = it)) },
                    placeholder = tr("dialogs.clientAction.keywordPlaceholder"), help = tr("dialogs.clientAction.keywordHelp"), enabled = on)
                ChipListField(tr("dialogs.clientAction.addCompetitor"), f.competitorUrls, { vm.updateForm(f.copy(competitorUrls = it)) },
                    placeholder = tr("dialogs.clientAction.competitorPlaceholder"), help = tr("dialogs.clientAction.competitorHelp"), enabled = on)
            }
            HorizontalDivider()
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                if (f.id != null) {
                    val current = clients.firstOrNull { it.id == f.id }
                    TextButton(onClick = { current?.let(vm::askDelete) }, enabled = on && current != null) {
                        Text(tr("dialogs.shared.delete"), color = MaterialTheme.colorScheme.error)
                    }
                    TextButton(onClick = { current?.let(vm::openLinks) }, enabled = on && current != null) { Text(tr("dialogs.clientAction.manageLinks")) }
                }
                Spacer(Modifier.weight(1f))
            }
            Row(Modifier.fillMaxWidth().padding(bottom = 12.dp), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = vm::closeForm, enabled = on) { Text(tr("dialogs.shared.cancel")) }
                Button(onClick = { vm.save() }, enabled = on && f.name.isNotBlank() && !f.emailInvalid, modifier = Modifier.testTag("saveClient")) {
                    if (f.saving) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                    else Text(if (f.id != null) tr("dialogs.clientAction.saveChanges") else tr("dialogs.clientAction.createClient"))
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun LinksSheet(l: ClientLinks, vm: ClientsViewModel) {
    val items = tr("clients.page.linkProjectsPlural")
    ModalBottomSheet(onDismissRequest = vm::closeLinks, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 16.dp).testTag("clientLinks")) {
            Text(
                tr("dialogs.linking.title", "items" to items, "type" to "client", "name" to l.client.name),
                Modifier.padding(vertical = 8.dp).semantics { heading() }, style = MaterialTheme.typography.titleMedium,
            )
            SearchField(l.search, { q -> vm.updateLinks { it.copy(search = q) } }, tr("dialogs.linking.search", "items" to items))
            val shown = l.projects.filter { l.search.isBlank() || it.name.contains(l.search.trim(), ignoreCase = true) }
            LazyColumn(Modifier.fillMaxWidth().weight(1f, fill = false)) {
                when {
                    l.loading -> item { LoadingRow(tr("dialogs.linking.loading", "items" to items)) }
                    l.projects.isEmpty() -> item { Text(tr("dialogs.linking.noneToLink", "items" to items), Modifier.padding(16.dp)) }
                    shown.isEmpty() -> item { Text(tr("dialogs.linking.noneMatching", "items" to items), Modifier.padding(16.dp)) }
                    else -> items(shown, key = { it.id }) { p ->
                        val on = p.id in l.selected
                        Row(
                            Modifier.fillMaxWidth().clickable(enabled = !l.saving) { vm.updateLinks { it.copy(selected = if (on) it.selected - p.id else it.selected + p.id) } }
                                .padding(vertical = 2.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Checkbox(on, null)
                            Text(p.name, Modifier.weight(1f))
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = vm::closeLinks, enabled = !l.saving) { Text(tr("dialogs.shared.cancel")) }
                Button(onClick = { vm.saveLinks() }, enabled = !l.loading && !l.saving && l.selected != l.original) {
                    if (l.saving) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp) else Text(tr("dialogs.linking.saveLinks"))
                }
            }
        }
    }
}
