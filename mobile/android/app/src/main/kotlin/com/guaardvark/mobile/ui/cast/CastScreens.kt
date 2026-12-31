package com.guaardvark.mobile.ui.cast

import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridScope
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.AddPhotoAlternate
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.RadioButtonUnchecked
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.ViewInAr
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.CastSampleDto
import com.guaardvark.mobile.net.CastSubjectDto
import com.guaardvark.mobile.net.CatalogVoice
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.VoiceState
import com.guaardvark.mobile.net.loraBaseGroups
import com.guaardvark.mobile.net.voiceStatus
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.edgeFade
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.directors.DirectorMessage
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.ZoomableImage
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import com.guaardvark.mobile.ui.theme.GxStatus

/** Where the Cast screens lead out of themselves. */
data class CastNav(
    /** The 3D page with an approved sample chosen, "<subject id>:<sample id>". */
    val make3d: (String) -> Unit = {},
    val openWeb: (String) -> Unit = {},
    val addKey: () -> Unit = {},
    /** Another Studio tab by its id (WebPages), on its native screen. */
    val openStudioTab: (String) -> Unit = {},
)

/**
 * [key] when the bundled web UI has it, else [fallback]: a string the machine's newer web UI
 * added shows once the app carries its translations, and the older wording until then.
 */
@Composable
private fun trIfKnown(key: String, fallback: @Composable () -> String, vararg args: Pair<String, Any?>): String =
    if (com.guaardvark.mobile.i18n.LocalI18n.current.has(key)) tr(key, *args) else fallback()

/** The web UI's strings carry markup for Trans; the phone shows them plain. */
private fun plainText(s: String) = s.replace(Regex("</?(bold|code|italic|b|strong|em)>"), "")

private const val KIND_CHARACTER = "character"
private val KINDS = listOf("character", "environment", "prop")

/** CastLibraryView.kindLabel */
@Composable
private fun kindLabel(kind: String?): String = when (kind) {
    in KINDS -> tr("filmCrew.kinds.$kind")
    else -> kind.orEmpty()
}

/** CastLibraryView.trainingStatusLabel */
@Composable
private fun trainingLabel(status: String?): String = when (status) {
    "untrained", "training", "trained", "failed" -> tr("filmCrew.trainingStatus.$status")
    else -> status.orEmpty()
}

@Composable
private fun statusColor(status: String?): Color = when (status) {
    "trained", "done" -> GxStatus.ok
    "training", "generating" -> GxStatus.working
    "failed" -> MaterialTheme.colorScheme.error
    else -> MaterialTheme.colorScheme.onSurfaceVariant
}

@Composable
private fun Pill(text: String, color: Color = MaterialTheme.colorScheme.onSurfaceVariant, modifier: Modifier = Modifier) {
    Text(
        text, modifier.background(color.copy(alpha = 0.14f), RoundedCornerShape(50)).padding(horizontal = 8.dp, vertical = 2.dp),
        style = MaterialTheme.typography.labelSmall, color = color, maxLines = 1, overflow = TextOverflow.Ellipsis,
    )
}

@Composable
private fun ActiveWhileShown(vm: CastViewModel) {
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setActive(true)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setActive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(true)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setActive(false) }
    }
}

@Composable
private fun MessageCard(m: DirectorMessage?, refusal: GxError.Refused?, onDismiss: () -> Unit, onAddKey: () -> Unit) {
    refusal?.let { RefusalNotice(it, onAddKey) }
    m ?: return
    val text = m.text?.takeIf { it.isNotBlank() } ?: m.key?.let { tr(it, *m.args.toList().toTypedArray()) } ?: return
    Card(
        Modifier.fillMaxWidth().testTag("castMessage"),
        colors = CardDefaults.cardColors(containerColor = if (m.warning) MaterialTheme.colorScheme.errorContainer else MaterialTheme.colorScheme.surfaceContainerHigh),
    ) {
        Row(Modifier.padding(start = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(plainText(text), Modifier.weight(1f).padding(vertical = 10.dp), color = if (m.warning) MaterialTheme.colorScheme.onErrorContainer else MaterialTheme.colorScheme.onSurface)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

/** A notice card in the web page's Alert colors. */
@Composable
private fun Notice(text: String, tone: String = "info", modifier: Modifier = Modifier, action: (@Composable () -> Unit)? = null) {
    val colors = MaterialTheme.colorScheme
    val (bg, fg) = when (tone) {
        "error" -> colors.errorContainer to colors.onErrorContainer
        "warning" -> GxStatus.working.copy(alpha = 0.16f) to colors.onSurface
        "success" -> GxStatus.ok.copy(alpha = 0.16f) to colors.onSurface
        else -> colors.surfaceContainerHigh to colors.onSurface
    }
    Column(modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(bg).padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(text, color = fg, style = MaterialTheme.typography.bodyMedium)
        action?.invoke()
    }
}

@Composable
private fun Caption(text: String, color: Color = MaterialTheme.colorScheme.onSurfaceVariant, modifier: Modifier = Modifier) =
    Text(text, modifier, style = MaterialTheme.typography.bodySmall, color = color)

@Composable
private fun SectionTitle(text: String) =
    Text(text, Modifier.padding(top = 6.dp).semantics { heading() }, style = MaterialTheme.typography.titleMedium)

/** The member's preview (its first reference photo), over its initials when there is none or it fails. */
@Composable
private fun SubjectThumb(s: CastSubjectDto, modifier: Modifier) {
    val media = LocalMachineMedia.current
    val initials = s.name.split(Regex("\\s+")).mapNotNull { it.firstOrNull()?.toString() }.joinToString("").take(2).uppercase().ifEmpty { "?" }
    Box(modifier.background(MaterialTheme.colorScheme.surfaceContainerHigh), contentAlignment = Alignment.Center) {
        Text(initials, style = MaterialTheme.typography.headlineSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        val loader = media.loader
        if (loader != null && s.refImagePaths.isNotEmpty()) {
            AsyncImage(
                model = media.model("/api/cast-library/subjects/${s.id}/preview"), contentDescription = s.name, imageLoader = loader,
                contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize(),
            )
        }
    }
}

// =================================================================================================
// The screen

@Composable
fun CastScreen(nav: CastNav, vm: CastViewModel = hiltViewModel()) {
    ActiveWhileShown(vm)
    val library by vm.library.collectAsStateWithLifecycle()
    val member by vm.member.collectAsStateWithLifecycle()
    BackHandler(member != null) { vm.select(null) }
    // Read the library here, not only inside the provider's lambda, so this scope recomposes when the
    // first read lands: the machine is known by then, and the media loader (the cards' pictures) with it.
    val lib = library
    val media = rememberMachineMedia(vm.machineId(), vm.clientNow())
    CompositionLocalProvider(LocalMachineMedia provides media) {
        val m = member
        if (m == null) LibraryContent(lib, vm, nav) else MemberContent(m, vm, nav)
    }
}

// =================================================================================================
// Library (CastStudioPage + CastLibraryView)

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun LibraryContent(state: CastLibraryState, vm: CastViewModel, nav: CastNav) {
    var newKind by remember { mutableStateOf<String?>(null) }
    var confirmDelete by remember { mutableStateOf<CastSubjectDto?>(null) }
    val subjects = state.subjects
    Box(Modifier.fillMaxSize()) {
        LazyVerticalGrid(
            GridCells.Adaptive(160.dp), Modifier.fillMaxSize().testTag("castLibrary"),
            contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 12.dp, bottom = 96.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            full {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(tr("cast.studio.title"), Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge)
                    Caption(tr("cast.studio.intro"))
                }
            }
            full { MessageCard(state.message, state.refusal, vm::clearLibraryMessage, nav.addKey) }
            state.loadError?.let { e ->
                full {
                    Notice(tr("filmCrew.castLibrary.loadFailed", "reason" to errorText(e)), "error") {
                        TextButton(onClick = { vm.loadLibrary() }) { Text(tr("filmCrew.castLibrary.retry")) }
                    }
                }
            }
            if (subjects == null) {
                full { Box(Modifier.fillMaxWidth().padding(40.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() } }
            } else if (subjects.isEmpty() && state.loadError == null) {
                full {
                    Column(Modifier.fillMaxWidth().padding(vertical = 32.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(tr("filmCrew.castLibrary.empty"), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Button(onClick = { newKind = KIND_CHARACTER }) { Text(tr("filmCrew.castLibrary.newSubject")) }
                    }
                }
            } else {
                // One section per kind, as the page's board has one card per kind; an unknown kind is listed with the props.
                KINDS.forEach { kind ->
                    val list = subjects.filter { (if (it.kind in KINDS) it.kind else "prop") == kind }
                    full {
                        Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(kindLabel(kind).replaceFirstChar { it.uppercase() } + "  ·  ${list.size}", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                            if (list.isEmpty()) TextButton(onClick = { newKind = kind }) { Text(tr("filmCrew.castLibrary.newSubject")) }
                        }
                    }
                    items(list, key = { "s-${it.id}" }) { s ->
                        SubjectCard(s, onOpen = { vm.select(s.id) }, onRemove = { confirmDelete = s })
                    }
                }
            }
        }
        ExtendedFloatingActionButton(
            onClick = { newKind = KIND_CHARACTER },
            icon = { Icon(Icons.Outlined.Add, null) }, text = { Text(tr("filmCrew.castLibrary.newSubject")) },
            modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp).testTag("newSubject"),
        )
    }
    newKind?.let { k -> NewSubjectSheet(k, state.creating, vm, onClose = { newKind = null }) }
    confirmDelete?.let { s ->
        AlertDialog(
            onDismissRequest = { confirmDelete = null },
            title = { Text(s.name) },
            text = { Text(tr("filmCrew.castLibrary.deleteConfirm")) },
            confirmButton = { TextButton(onClick = { confirmDelete = null; vm.deleteSubject(s.id) }, modifier = Modifier.testTag("confirmDeleteSubject")) { Text(tr("common.delete")) } },
            dismissButton = { TextButton(onClick = { confirmDelete = null }) { Text(tr("filmCrew.castLibrary.cancel")) } },
        )
    }
}

private fun LazyGridScope.full(content: @Composable () -> Unit) = item(span = { GridItemSpan(maxLineSpan) }) { content() }

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun SubjectCard(s: CastSubjectDto, onOpen: () -> Unit, onRemove: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Card(Modifier.fillMaxWidth().testTag("subject-${s.id}").combinedClickable(onClick = onOpen, onLongClick = { menu = true })) {
        SubjectThumb(s, Modifier.fillMaxWidth().aspectRatio(1f))
        Column(Modifier.padding(start = 10.dp, end = 2.dp, top = 6.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(s.name, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Box {
                    IconButton(onClick = { menu = true }, modifier = Modifier.size(36.dp)) { Icon(Icons.Outlined.MoreVert, tr("filmCrew.castLibrary.removeAria"), Modifier.size(18.dp)) }
                    DropdownMenu(menu, { menu = false }) {
                        DropdownMenuItem(text = { Text(tr("filmCrew.castLibrary.openStudio")) }, onClick = { menu = false; onOpen() })
                        HorizontalDivider()
                        DropdownMenuItem(text = { Text(tr("filmCrew.castLibrary.remove")) }, onClick = { menu = false; onRemove() })
                    }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Pill(kindLabel(s.kind), if (s.kind == KIND_CHARACTER) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.secondary)
                Pill(trainingLabel(s.trainingStatus), statusColor(s.trainingStatus))
            }
            s.triggerWord?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun NewSubjectSheet(initialKind: String, creating: Boolean, vm: CastViewModel, onClose: () -> Unit) {
    var name by rememberSaveable { mutableStateOf("") }
    var kind by rememberSaveable { mutableStateOf(initialKind) }
    var trigger by rememberSaveable { mutableStateOf("") }
    var description by rememberSaveable { mutableStateOf("") }
    var photos by remember { mutableStateOf<List<StagedPhoto>>(emptyList()) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { uris -> photos = photos + vm.staged(uris) }
    ModalBottomSheet(onDismissRequest = { if (!creating) onClose() }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("newSubjectSheet"),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(tr("filmCrew.castLibrary.addTitle"), style = MaterialTheme.typography.titleLarge)
            OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth().testTag("subjectName"), label = { Text(tr("filmCrew.castLibrary.name")) }, singleLine = true)
            Text(tr("filmCrew.castLibrary.kind"), style = MaterialTheme.typography.labelLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                KINDS.forEach { k -> FilterChip(kind == k, { kind = k }, label = { Text(kindLabel(k)) }) }
            }
            if (kind == KIND_CHARACTER) {
                OutlinedTextField(trigger, { trigger = it }, Modifier.fillMaxWidth(), label = { Text(tr("filmCrew.castLibrary.triggerWord")) }, singleLine = true,
                    supportingText = { Text(tr("filmCrew.castLibrary.triggerWordHelp")) })
            }
            OutlinedTextField(description, { description = it }, Modifier.fillMaxWidth(), label = { Text(tr("filmCrew.castLibrary.description")) }, minLines = 2)
            Text(tr("filmCrew.castLibrary.referenceImages"), style = MaterialTheme.typography.labelLarge)
            if (photos.isNotEmpty()) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    photos.forEach { p ->
                        Box(Modifier.size(72.dp).clip(RoundedCornerShape(8.dp))) {
                            AsyncImage(model = p.uri, contentDescription = p.name, contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize())
                            IconButton(onClick = { photos = photos - p }, modifier = Modifier.align(Alignment.TopEnd).size(28.dp).background(Color.Black.copy(alpha = 0.45f), RoundedCornerShape(50))) {
                                Icon(Icons.Outlined.Close, tr("common.close"), Modifier.size(16.dp), tint = Color.White)
                            }
                        }
                    }
                }
                Caption(tr("filmCrew.upload.ready", "count" to photos.size) + " · " + tr("filmCrew.castLibrary.uploadAfterSave"))
            }
            OutlinedButton(onClick = { pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }) {
                Icon(Icons.Outlined.AddPhotoAlternate, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(R.string.create_photos))
            }
            Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onClose, enabled = !creating) { Text(tr("filmCrew.castLibrary.cancel")) }
                Spacer(Modifier.width(8.dp))
                Button(
                    onClick = { vm.create(name.trim(), kind, description, if (kind == KIND_CHARACTER) trigger.trim() else "", photos, onClose) },
                    enabled = !creating && name.isNotBlank(), modifier = Modifier.testTag("saveSubject"),
                ) { Text(if (creating) tr("filmCrew.castLibrary.saving") else tr("filmCrew.castLibrary.save")) }
            }
        }
    }
}

// =================================================================================================
// One member (CastMemberPage)

private enum class MemberTab { OVERVIEW, TRAINING, GENERATE, VERSIONS }

@Composable
private fun MemberContent(m: CastMemberState, vm: CastViewModel, nav: CastNav) {
    val s = m.subject
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { vm.select(null) }, modifier = Modifier.testTag("castBack")) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, tr("cast.page.backAria")) }
            Text(s?.name ?: "", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (m.settling) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            // Scheduling a training run and the member's 3D models are still on the web page.
            var more by remember { mutableStateOf(false) }
            Box {
                IconButton(onClick = { more = true }) { Icon(Icons.Outlined.MoreVert, stringResource(R.string.open_in_web_ui)) }
                DropdownMenu(more, { more = false }) {
                    DropdownMenuItem(text = { Text(stringResource(R.string.open_in_web_ui)) }, onClick = { more = false; nav.openWeb("/cast/${m.id}") })
                }
            }
        }
        if (s == null) {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                MessageCard(m.message, m.refusal, vm::clearMessage, nav.addKey)
                when {
                    m.loading -> Box(Modifier.fillMaxWidth().padding(40.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
                    m.notFound -> Notice(tr("cast.errors.notFound"), "error")
                }
                TextButton(onClick = { vm.select(null) }) { Text(tr("cast.page.backToStudio")) }
            }
            return@Column
        }
        HeaderChips(s, m)
        RefProcessingStatus(m.refProcessing, Modifier.padding(horizontal = 16.dp))
        var tab by rememberSaveable(s.id) { mutableStateOf(MemberTab.OVERVIEW) }
        val generateTitle = when (s.kind) {
            "environment" -> tr("cast.tabs.generateEnvironment")
            "prop" -> tr("cast.tabs.generateProp")
            else -> tr("cast.tabs.generate")
        }
        val strip = rememberScrollState()
        PrimaryScrollableTabRow(selectedTabIndex = tab.ordinal, modifier = Modifier.edgeFade(strip), scrollState = strip, edgePadding = 8.dp, containerColor = MaterialTheme.colorScheme.background) {
            listOf(tr("cast.tabs.overview"), tr("cast.tabs.trainingData"), generateTitle, tr("cast.tabs.versions")).forEachIndexed { i, label ->
                Tab(selected = tab.ordinal == i, onClick = { tab = MemberTab.entries[i] }, text = { Text(label, maxLines = 1) }, modifier = Modifier.testTag("castTab-$i"))
            }
        }
        val top: @Composable () -> Unit = { MessageCard(m.message, m.refusal, vm::clearMessage, nav.addKey) }
        when (tab) {
            MemberTab.OVERVIEW -> OverviewTab(s, m, vm, nav, top)
            MemberTab.TRAINING -> TrainingTab(s, m, vm, top)
            MemberTab.GENERATE -> GenerateTab(s, m, vm, nav, top)
            MemberTab.VERSIONS -> VersionsTab(s, m, vm, nav, top)
        }
    }
}

@Composable
private fun HeaderChips(s: CastSubjectDto, m: CastMemberState) {
    var baseInfo by remember { mutableStateOf(false) }
    FlowRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Pill(s.kind.orEmpty())
        Pill(s.trainingStatus.orEmpty(), statusColor(s.trainingStatus))
        Row(
            Modifier.clip(RoundedCornerShape(50)).clickable { baseInfo = true },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Pill(s.baseModelName ?: s.baseModelId ?: tr("cast.page.baseUnknown"), if (s.trainReady == false) GxStatus.working else MaterialTheme.colorScheme.primary)
            Icon(Icons.Outlined.Info, null, Modifier.padding(start = 2.dp).size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
    if (baseInfo) {
        AlertDialog(
            onDismissRequest = { baseInfo = false },
            text = { Text(s.trainStatusNote ?: tr("cast.page.baseTooltip")) },
            confirmButton = { TextButton(onClick = { baseInfo = false }) { Text(tr("common.ok")) } },
        )
    }
}

/** One column the tab scrolls; each tab is a list of full-width rows, with a two-up grid where the page has one. */
@Composable
private fun TabGrid(tag: String, content: LazyGridScope.() -> Unit) {
    LazyVerticalGrid(
        GridCells.Fixed(2), Modifier.fillMaxSize().imePadding().testTag(tag),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 48.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        content = content,
    )
}

/** ChangedElsewhereNotice: someone saved a field this form is editing. */
@Composable
private fun ChangedElsewhere(conflicts: List<String>, labels: Map<String, String>, onReload: () -> Unit, onKeep: () -> Unit) {
    if (conflicts.isEmpty()) return
    val names = conflicts.map { labels[it] ?: it }.distinct().joinToString(", ")
    Notice(tr("layoutCommon.changedElsewhere.message", "names" to names), "warning") {
        Row {
            TextButton(onClick = onReload) { Text(tr("common.reload")) }
            TextButton(onClick = onKeep) { Text(tr("layoutCommon.changedElsewhere.keepMine")) }
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Overview

@Composable
private fun OverviewTab(s: CastSubjectDto, m: CastMemberState, vm: CastViewModel, nav: CastNav, top: @Composable () -> Unit) {
    val f = m.overview
    var confirmSync by remember { mutableStateOf(false) }
    var voiceSheet by remember { mutableStateOf(false) }
    TabGrid("castOverview") {
        full { top() }
        full { SubjectThumb(s, Modifier.fillMaxWidth().height(220.dp).clip(RoundedCornerShape(14.dp))) }
        full {
            ChangedElsewhere(
                f.conflicts,
                mapOf("name" to tr("cast.fields.name"), "trigger_word" to tr("cast.fields.triggerWord"), "voice_id" to tr("cast.fields.voice"), "description" to tr("cast.fields.description"), "bible" to tr("cast.fields.bible")),
                vm::overviewReload, vm::overviewKeep,
            )
        }
        full { OutlinedTextField(f.value("name"), { vm.editOverview("name", it) }, Modifier.fillMaxWidth().testTag("castName"), label = { Text(tr("cast.fields.name")) }, singleLine = true) }
        if (s.kind == KIND_CHARACTER) full {
            OutlinedTextField(f.value("trigger_word"), { vm.editOverview("trigger_word", it) }, Modifier.fillMaxWidth(), label = { Text(tr("cast.overview.triggerLabel")) },
                singleLine = true, supportingText = { Text(tr("cast.overview.triggerHelp")) })
        }
        full { VoiceField(f.value("voice_id"), m, enabled = !m.saving, onOpen = { voiceSheet = true }, nav = nav) }
        full {
            OutlinedTextField(f.value("description"), { vm.editOverview("description", it) }, Modifier.fillMaxWidth(), label = { Text(tr("cast.fields.description")) },
                minLines = 3, supportingText = { Text(tr("cast.overview.descriptionHelp")) })
        }
        full {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                HorizontalDivider(Modifier.padding(vertical = 4.dp))
                SectionTitle(tr("cast.fields.bible"))
                Caption(tr("cast.overview.bibleHelp"))
                if (s.refImagePaths.isNotEmpty() && !s.bibleVisionGrounded) {
                    Notice(plainText(if (s.bibleManualOverride) tr("cast.overview.manualEditWarning") else tr("cast.overview.mismatchWarning")), "warning")
                }
            }
        }
        full {
            OutlinedTextField(f.value("bible"), { vm.editOverview("bible", it) }, Modifier.fillMaxWidth().testTag("castBible"), label = { Text(tr("cast.fields.bible")) }, minLines = 5,
                supportingText = {
                    Text(when {
                        s.bibleVisionGrounded -> tr("cast.overview.bibleGrounded")
                        s.bibleManualOverride -> tr("cast.overview.bibleManual")
                        else -> tr("cast.overview.bibleNotSynced")
                    })
                })
        }
        full {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                Button(onClick = { vm.saveOverview() }, enabled = !m.saving && f.value("name").isNotBlank() && f.isDirty, modifier = Modifier.testTag("saveOverview")) {
                    Text(if (m.saving) tr("cast.common.saving") else tr("cast.overview.save"))
                }
                OutlinedButton(
                    onClick = { if (f.changes.containsKey("bible")) confirmSync = true else vm.syncBible() },
                    enabled = !m.syncing && !m.busy && s.refImagePaths.isNotEmpty(),
                ) { Text(if (m.syncing) tr("cast.overview.scanning") else tr("cast.overview.sync")) }
                if (m.savedNote && !f.isDirty) Caption(tr("cast.common.saved"), GxStatus.ok)
                if (f.isDirty && !m.saving) Caption(tr("cast.common.unsaved"))
            }
        }
    }
    if (confirmSync) {
        AlertDialog(
            onDismissRequest = { confirmSync = false },
            text = { Text(tr("cast.overview.syncConfirm")) },
            confirmButton = { TextButton(onClick = { confirmSync = false; vm.syncBible() }) { Text(tr("cast.overview.sync")) } },
            dismissButton = { TextButton(onClick = { confirmSync = false }) { Text(tr("cast.common.cancel")) } },
        )
    }
    if (voiceSheet) VoiceSheet(f.value("voice_id"), m, onPick = { vm.editOverview("voice_id", it); voiceSheet = false }, onClose = { voiceSheet = false })
}

/** CastVoicePicker's field and the notices under it. */
@Composable
private fun VoiceField(value: String, m: CastMemberState, enabled: Boolean, onOpen: () -> Unit, nav: CastNav) {
    val (state, voice) = voiceStatus(value, m.voices)
    val id = value.trim().takeUnless { it == "default" }.orEmpty()
    val shown = when (state) {
        VoiceState.DEFAULT -> tr("filmCrew.voicePicker.defaultVoice")
        VoiceState.SAVED -> tr("filmCrew.voicePicker.savedVoiceValue", "voice" to voice?.label)
        VoiceState.LANGUAGE_NOT_INSTALLED -> "${voice?.label} (${voice?.id}) · " + tr("filmCrew.voicePicker.installLanguageFirst", "language" to voice?.language)
        VoiceState.INSTALLED -> "${voice?.label} (${voice?.id})"
        VoiceState.NOT_INSTALLED -> "${voice?.label} (${voice?.id}) · " + tr("filmCrew.voicePicker.notInstalledLower")
        VoiceState.SAVED_GONE -> tr("filmCrew.voicePicker.savedVoiceGone", "id" to id)
        VoiceState.INVALID -> tr("filmCrew.voicePicker.notFoundryVoice", "id" to id)
        VoiceState.UNKNOWN -> id
    }
    val fallback = m.voices?.index?.get(m.voices.defaultId)?.label?.replace(Regex("\\s*\\(default\\)\\s*$", RegexOption.IGNORE_CASE), "") ?: tr("filmCrew.voicePicker.defaultVoiceLower")
    val helper = when (state) {
        VoiceState.DEFAULT -> tr("filmCrew.voicePicker.defaultHint", "voice" to fallback)
        VoiceState.INSTALLED -> tr("filmCrew.voicePicker.installedHint", "group" to voice?.group)
        VoiceState.SAVED -> tr("filmCrew.voicePicker.savedVoiceHint")
        else -> null
    }
    val dropped = state == VoiceState.INVALID || state == VoiceState.SAVED_GONE
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Box {
            OutlinedTextField(
                shown, {}, Modifier.fillMaxWidth(), readOnly = true, enabled = enabled, isError = dropped,
                label = { Text(tr("filmCrew.voicePicker.label")) }, supportingText = helper?.let { h -> { Text(h) } },
            )
            Box(Modifier.matchParentSize().clickable(enabled = enabled, onClick = onOpen).testTag("castVoice"))
        }
        when (state) {
            VoiceState.INVALID -> Notice(tr("filmCrew.voicePicker.invalidAlert", "id" to id), "error")
            VoiceState.SAVED_GONE -> Notice(tr("filmCrew.voicePicker.savedVoiceGoneAlert", "id" to id), "error")
            VoiceState.LANGUAGE_NOT_INSTALLED -> Notice(
                tr("filmCrew.voicePicker.languageNotInstalledAlert", "voice" to voice?.label, "language" to voice?.language, "name" to (voice?.installName ?: voice?.language)), "warning",
            ) { TextButton(onClick = { nav.openWeb("/audio?models=" + Uri.encode(voice?.installId ?: "kokoro")) }) { Text(tr("filmCrew.voicePicker.manageModels")) } }
            VoiceState.NOT_INSTALLED -> Notice(tr("filmCrew.voicePicker.notInstalledAlert", "voice" to voice?.label), "warning") {
                TextButton(onClick = { nav.openWeb("/audio?models=kokoro") }) { Text(tr("filmCrew.voicePicker.manageModels")) }
            }
            else -> {}
        }
        if (m.voicesFailed) Notice(tr("filmCrew.voicePicker.loadFailed"))
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun VoiceSheet(value: String, m: CastMemberState, onPick: (String) -> Unit, onClose: () -> Unit) {
    val (state, _) = voiceStatus(value, m.voices)
    val id = value.trim()
    ModalBottomSheet(onDismissRequest = onClose) {
        androidx.compose.foundation.lazy.LazyColumn(Modifier.fillMaxWidth().navigationBarsPadding().testTag("voiceSheet")) {
            item { VoiceRow(tr("filmCrew.voicePicker.defaultVoice"), tr("filmCrew.voicePicker.foundryChooses"), state == VoiceState.DEFAULT) { onPick("") } }
            if (state == VoiceState.INVALID || state == VoiceState.SAVED_GONE || state == VoiceState.UNKNOWN) item {
                val cap = when (state) {
                    VoiceState.SAVED_GONE -> tr("filmCrew.voicePicker.savedVoiceGoneCaption")
                    VoiceState.INVALID -> tr("filmCrew.voicePicker.savedInvalid")
                    else -> tr("filmCrew.voicePicker.saved")
                }
                VoiceRow(id, cap, true, error = state != VoiceState.UNKNOWN) { onPick(id) }
            }
            val saved = m.voices?.saved.orEmpty()
            if (saved.isNotEmpty()) {
                item { VoiceHeader(tr("filmCrew.voicePicker.myVoices")) }
                saved.forEach { v -> item(key = "saved-${v.id}") { VoiceRow(v.label, v.clip, id == v.id) { onPick(v.id) } } }
            }
            m.voices?.groups.orEmpty().forEach { g ->
                item(key = "g-${g.label}") { VoiceHeader(g.label) }
                g.voices.forEach { v -> item(key = "v-${g.label}-${v.id}") { CatalogRow(v, id == v.id, g.languageInstalled) { onPick(v.id) } } }
            }
            item { Spacer(Modifier.height(16.dp)) }
        }
    }
}

@Composable
private fun VoiceHeader(text: String) =
    Text(text, Modifier.fillMaxWidth().padding(start = 16.dp, top = 14.dp, bottom = 4.dp), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)

@Composable
private fun VoiceRow(title: String, sub: String?, selected: Boolean, error: Boolean = false, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).heightIn(min = 52.dp).padding(horizontal = 16.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        RadioButton(selected, onClick)
        Column(Modifier.weight(1f)) {
            Text(title)
            sub?.takeIf { it.isNotBlank() }?.let { Caption(it, if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }
}

@Composable
private fun CatalogRow(v: CatalogVoice, selected: Boolean, languageInstalled: Boolean?, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).heightIn(min = 52.dp).padding(horizontal = 16.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        RadioButton(selected, onClick)
        Column(Modifier.weight(1f)) {
            Text(v.label)
            Caption(v.id)
        }
        when {
            languageInstalled == false -> Pill(tr("filmCrew.voicePicker.installLanguageFirst", "language" to v.language), GxStatus.working)
            v.installed == false -> Pill(tr("filmCrew.voicePicker.notInstalled"), GxStatus.working)
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Training Data

@Composable
private fun TrainingTab(s: CastSubjectDto, m: CastMemberState, vm: CastViewModel, top: @Composable () -> Unit) {
    val media = LocalMachineMedia.current
    val f = m.training
    val refCount = s.refImagePaths.size
    val approvedCount = m.approvedPending.size
    val lastTrained = s.lastTrainedImagePaths.size
    val pool = refCount + approvedCount
    val pendingAmend = lastTrained > 0 && pool > lastTrained
    val training = s.training
    val trainable = refCount > 0 || approvedCount > 0
    var deleteIndex by remember { mutableStateOf<Int?>(null) }
    var confirmImported by remember { mutableStateOf(false) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { uris -> vm.uploadRefs(uris) }
    val onTrain: () -> Unit = { if (s.importedLora) confirmImported = true else vm.train() }
    TabGrid("castTraining") {
        full { top() }
        full {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Caption(tr("cast.trainingData.intro"))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Pill(tr("cast.trainingData.currentPool", "count" to pool))
                    if (lastTrained > 0) Pill(tr("cast.trainingData.lastTrained", "count" to lastTrained), GxStatus.ok)
                    if (pendingAmend) Pill(tr("cast.trainingData.pendingAmend"), GxStatus.working)
                    if (lastTrained == 0 && s.trainingStatus == "trained") Pill(tr("cast.trainingData.trainedNoList"))
                }
            }
        }
        // The pool: uploaded and promoted references, then approved samples waiting for promotion.
        full {
            val loader = media.loader
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.testTag("castRefs")) {
                s.refImagePaths.forEachIndexed { i, path ->
                    val badge = when {
                        path in s.lastTrainedImagePaths -> tr("cast.trainStatus.trained") to GxStatus.ok
                        training -> tr("cast.trainStatus.training") to GxStatus.working
                        else -> tr("cast.trainStatus.ref") to Color.White
                    }
                    PoolThumb(if (loader != null) media.model("/api/cast-library/subjects/${s.id}/refs/$i/image") else null, path.substringAfterLast('/'), badge, Modifier.testTag("ref-$i")) { deleteIndex = i }
                }
                m.approvedPending.filter { it.imageUrl != null }.forEach { smp ->
                    val badge = (if (training) tr("cast.trainStatus.training") to GxStatus.working else tr("cast.trainStatus.approved") to MaterialTheme.colorScheme.primary)
                    PoolThumb(if (loader != null) media.model(smp.imageUrl!!) else null, smp.angle ?: tr("cast.generate.sampleName", "number" to smp.index + 1), badge, Modifier, null)
                }
            }
        }
        full {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedButton(
                        onClick = { pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
                        enabled = m.uploading == null, modifier = Modifier.testTag("addRefs"),
                    ) { Icon(Icons.Outlined.AddPhotoAlternate, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(R.string.create_photos)) }
                    Spacer(Modifier.width(10.dp))
                    Caption(tr("cast.trainingData.uploadHelp"), modifier = Modifier.weight(1f))
                }
                m.uploading?.let { p -> LinearProgressIndicator({ p }, Modifier.fillMaxWidth()) }
                if (m.skipped.isNotEmpty()) Caption(tr("filmCrew.upload.skipped", "files" to m.skipped.joinToString(", ")), GxStatus.working)
            }
        }
        // Hyperparameters
        full {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                HorizontalDivider(Modifier.padding(vertical = 6.dp))
                SectionTitle(tr("cast.trainingData.hyperparameters"))
                Caption(tr("cast.trainingData.hyperparametersHelp"))
                ChangedElsewhere(
                    f.conflicts,
                    mapOf("base_model_id" to tr("cast.fields.trainBase"), "resolution" to tr("cast.fields.resolution"), "rank" to tr("cast.fields.rank"),
                        "alpha" to tr("cast.fields.alpha"), "learning_rate" to tr("cast.fields.learningRate"), "steps" to tr("cast.fields.steps")),
                    vm::trainingReload, vm::trainingKeep,
                )
                Text(tr("cast.fields.trainBase"), style = MaterialTheme.typography.labelLarge)
                val base = f.value("base_model_id").ifBlank { "zimage-turbo" }
                val offered = listOf("zimage-turbo" to tr("cast.trainingData.baseZimage"), "flux-dev" to tr("cast.trainingData.baseFlux"), "sdxl-legacy" to tr("cast.trainingData.baseSdxl"))
                // A base set elsewhere (Settings, another machine's web UI) that this list does not name is shown as it is, never changed on its own.
                val shown = if (offered.any { it.first == base }) offered else listOf(base to (s.baseModelName?.takeIf { s.baseModelId == base } ?: base)) + offered
                shown.forEach { (id, label) ->
                    Row(Modifier.fillMaxWidth().clickable { vm.editTraining("base_model_id", id) }.heightIn(min = 44.dp), verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(base == id, { vm.editTraining("base_model_id", id) })
                        Text(label)
                    }
                }
                Caption(tr("cast.trainingData.trainBaseHelp"))
            }
        }
        item { NumberField(f.value("resolution"), { vm.editTraining("resolution", it) }, tr("cast.fields.resolution"), tr("cast.trainingData.resolutionHelp")) }
        item { NumberField(f.value("rank"), { vm.editTraining("rank", it) }, tr("cast.fields.rank"), "4–64") }
        item { NumberField(f.value("alpha"), { vm.editTraining("alpha", it) }, tr("cast.fields.alpha"), tr("cast.trainingData.alphaHelp")) }
        item { NumberField(f.value("learning_rate"), { vm.editTraining("learning_rate", it) }, tr("cast.fields.learningRate"), null) }
        full { NumberField(f.value("steps"), { vm.editTraining("steps", it) }, tr("cast.trainingData.stepsOptional"), tr("cast.trainingData.stepsHelp")) }
        full {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                OutlinedButton(onClick = { vm.saveTraining() }, enabled = !m.savingTraining && !training && f.isDirty) {
                    Text(if (m.savingTraining) tr("cast.common.saving") else tr("cast.trainingData.saveSettings"))
                }
                if (m.trainingSaved && !f.isDirty) Caption(tr("cast.common.saved"), GxStatus.ok)
                if (f.isDirty && !m.savingTraining) Caption(tr("cast.trainingData.unsavedSettings"))
            }
        }
        // Train
        full {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                HorizontalDivider(Modifier.padding(vertical = 6.dp))
                SectionTitle(tr("cast.trainingData.trainTitle"))
                val images = tr("cast.trainingSetImages", "count" to refCount)
                val poolText = when {
                    refCount > 0 && approvedCount > 0 -> tr("cast.trainingData.poolPending", "images" to images, "count" to approvedCount)
                    refCount > 0 -> tr("cast.trainingData.pool", "images" to images)
                    approvedCount > 0 -> tr("cast.trainingData.noUploads", "count" to approvedCount)
                    else -> tr("cast.trainingData.nothingToTrain")
                }
                Caption(poolText + " " + tr("cast.trainingData.incorporates"))
                s.captionCoverage?.takeIf { it.images > 0 }?.let { cc ->
                    val bare = cc.bareCaptions > cc.images / 2.0
                    val args = arrayOf<Pair<String, Any?>>("rich" to cc.richCaptions, "bare" to cc.bareCaptions, "images" to cc.images)
                    Caption(if (bare) tr("cast.trainingData.captionsMostlyBare", *args) else tr("cast.trainingData.captions", *args), if (bare) GxStatus.working else MaterialTheme.colorScheme.onSurfaceVariant)
                }
                AdapterNotice(m, vm)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Button(onClick = onTrain, enabled = !m.busy && !training && trainable, modifier = Modifier.testTag("trainLora"),
                        colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.secondary)) {
                        Text(when { training -> tr("cast.trainingData.training"); pendingAmend -> tr("cast.trainingData.trainAmend"); else -> tr("cast.trainingData.train") })
                    }
                    if (training || m.trainingJob != null) {
                        OutlinedButton(onClick = { vm.cancelTrain() }, enabled = !m.busy) { Text(tr("cast.trainingData.cancelTraining"), color = MaterialTheme.colorScheme.error) }
                    }
                }
                if (s.trainingStatus != null && s.trainingStatus != "untrained") {
                    val label = if (pendingAmend && s.trainingStatus == "trained") tr("cast.trainingData.trainedPendingAmend") else s.trainingStatus
                    Caption(tr("cast.trainingData.status", "status" to label) + if (lastTrained > 0) " " + tr("cast.trainingData.lastVerified", "count" to lastTrained) else "")
                }
                if (training || m.trainingJob != null) {
                    val job = m.trainingJob
                    val p = job?.progress
                    if (p != null) LinearProgressIndicator({ (p / 100).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth()) else LinearProgressIndicator(Modifier.fillMaxWidth())
                    Caption(listOfNotNull(
                        job?.message?.takeIf { it.isNotBlank() } ?: tr("cast.trainingData.running"),
                        job?.jobId?.let { tr("cast.trainingData.jobRef", "id" to it.take(12)) },
                        tr("cast.trainingData.busyNote"),
                    ).joinToString(" · "))
                }
                TrainingOutcome(s)
            }
        }
    }
    deleteIndex?.let { i ->
        AlertDialog(
            onDismissRequest = { deleteIndex = null },
            title = { Text(tr("filmCrew.upload.deleteTitle")) },
            text = { Text(tr("filmCrew.upload.deleteText")) },
            confirmButton = { TextButton(onClick = { deleteIndex = null; vm.deleteRef(i) }, modifier = Modifier.testTag("confirmDeleteRef")) { Text(tr("filmCrew.upload.delete")) } },
            dismissButton = { TextButton(onClick = { deleteIndex = null }) { Text(tr("filmCrew.upload.cancel")) } },
        )
    }
    if (confirmImported) ConfirmImported(onYes = { confirmImported = false; vm.train() }, onNo = { confirmImported = false })
}

@Composable
private fun ConfirmImported(onYes: () -> Unit, onNo: () -> Unit) {
    AlertDialog(
        onDismissRequest = onNo,
        text = { Text(tr("cast.trainingData.replaceImportedConfirm")) },
        confirmButton = { TextButton(onClick = onYes) { Text(tr("cast.trainingData.train")) } },
        dismissButton = { TextButton(onClick = onNo) { Text(tr("cast.common.cancel")) } },
    )
}

@Composable
private fun PoolThumb(model: Any?, name: String, badge: Pair<String, Color>, modifier: Modifier, onDelete: (() -> Unit)?) {
    val media = LocalMachineMedia.current
    Box(modifier.size(88.dp).clip(RoundedCornerShape(10.dp)).background(MaterialTheme.colorScheme.surfaceContainerHigh)) {
        val loader = media.loader
        if (model != null && loader != null) AsyncImage(model = model, contentDescription = name, imageLoader = loader, contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize())
        else Text(name, Modifier.align(Alignment.Center).padding(4.dp), style = MaterialTheme.typography.labelSmall, maxLines = 3)
        Text(
            badge.first, Modifier.align(Alignment.BottomStart).padding(3.dp).background(Color.Black.copy(alpha = 0.6f), RoundedCornerShape(50)).padding(horizontal = 6.dp, vertical = 1.dp),
            style = MaterialTheme.typography.labelSmall, color = badge.second, maxLines = 1,
        )
        if (onDelete != null) {
            IconButton(onClick = onDelete, modifier = Modifier.align(Alignment.TopEnd).size(30.dp).padding(3.dp).background(Color.Black.copy(alpha = 0.5f), RoundedCornerShape(50))) {
                Icon(Icons.Outlined.Close, tr("filmCrew.upload.deleteAria"), Modifier.size(15.dp), tint = Color.White)
            }
        }
    }
}

@Composable
private fun NumberField(value: String, onChange: (String) -> Unit, label: String, help: String?) {
    OutlinedTextField(
        value, { v -> onChange(v.filter { it.isDigit() || it == '.' || it == 'e' || it == 'E' || it == '-' }) }, Modifier.fillMaxWidth(),
        label = { Text(label, maxLines = 1, overflow = TextOverflow.Ellipsis) }, singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
        supportingText = help?.let { h -> { Text(h, maxLines = 2) } },
    )
}

/** TrainAdapterInstall: what training on the base reads besides its render files, and the one Install that fetches it. */
@Composable
private fun AdapterNotice(m: CastMemberState, vm: CastViewModel) {
    val a = m.adapter ?: return
    if (!a.needed) return
    val name = a.name.orEmpty()
    // A base trained by ai-toolkit needs its full training weights, not an adapter.
    val weights = a.kind == "weights"
    if (a.installed) {
        Caption(if (weights) trIfKnown("cast.trainingData.weightsInstalled", { tr("cast.trainingData.adapterInstalled", "name" to name) }, "name" to name)
            else tr("cast.trainingData.adapterInstalled", "name" to name))
        return
    }
    fun mb(v: Double?) = v?.let { if (it == Math.floor(it)) it.toLong() else it }
    val trainer = a.trainer?.takeIf { !it.installed }
    val trainerArgs = trainer?.let { t -> arrayOf<Pair<String, Any?>>("name" to t.name, "size" to Math.round((t.sizeMb ?: 0.0) / 1000), "license" to t.license, "source" to t.source) }
    val adapterText = tr("cast.trainingData.adapterMissing", "name" to name, "size" to mb(a.sizeMb), "license" to a.license, "source" to a.source)
    val filesText = if (weights) trIfKnown(
        "cast.trainingData.weightsMissing", { adapterText },
        "name" to name, "size" to Math.round((a.sizeMb ?: 0.0) / 1000), "license" to (a.licenseInfo?.name ?: ""), "source" to a.source,
    ) else adapterText
    val missingText = when {
        trainerArgs != null && a.filesInstalled == true -> trIfKnown("cast.trainingData.trainerMissing", { filesText }, *trainerArgs)
        trainerArgs != null -> filesText + trIfKnown("cast.trainingData.trainerAlso", { "" }, *trainerArgs).let { if (it.isBlank()) "" else " $it" }
        else -> filesText
    }
    val running = a.install?.state == "running"
    val pct = a.install?.progress ?: 0.0
    val runningText = if (a.install?.step == "trainer" && trainer != null) {
        trIfKnown("cast.trainingData.trainerInstalling", { tr("cast.trainingData.adapterInstalling", "name" to trainer.name, "progress" to pct.toInt()) }, "name" to trainer.name, "progress" to pct.toInt())
    } else tr("cast.trainingData.adapterInstalling", "name" to name, "progress" to pct.toInt())
    Notice(if (running) runningText else missingText, "warning", Modifier.testTag("adapterNotice")) {
        if (running) LinearProgressIndicator({ (pct / 100).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth())
        if (a.install?.state == "failed") Caption(tr("cast.trainingData.adapterFailed", "error" to a.install?.error), MaterialTheme.colorScheme.error)
        // The machine refuses this Install for a license that bars the use set on it, and says why.
        if (a.commercialBlocked) a.commercialBlockReason?.let { Caption(it, MaterialTheme.colorScheme.error) }
        TextButton(onClick = { vm.installAdapter() }, enabled = !running, modifier = Modifier.testTag("installAdapter")) { Text(tr("cast.trainingData.adapterInstall")) }
    }
}

/** RefProcessingStatus: "Reading photos 12 / 82" with a bar, or why they could not be read. Nothing once read cleanly. */
@Composable
private fun RefProcessingStatus(r: com.guaardvark.mobile.net.RefProcessingDto?, modifier: Modifier = Modifier) {
    r ?: return
    if (r.active) {
        val total = r.total
        val done = minOf(r.done, total)
        val counting = r.phase == "captioning" && total > 0
        val label = when {
            r.phase == "identity" -> trIfKnown("filmCrew.refProcessing.identity", { "" })
            r.status == "queued" -> trIfKnown("filmCrew.refProcessing.queued", { "0 / $total" }, "count" to total)
            else -> trIfKnown("filmCrew.refProcessing.reading", { "$done / $total" }, "done" to done, "total" to total)
        }
        Column(modifier.fillMaxWidth().padding(vertical = 4.dp).testTag("refProcessing")) {
            if (label.isNotBlank()) Caption(label)
            if (counting) LinearProgressIndicator({ done.toFloat() / total }, Modifier.fillMaxWidth()) else LinearProgressIndicator(Modifier.fillMaxWidth())
        }
        return
    }
    val unknown = trIfKnown("filmCrew.refProcessing.unknownReason", { "" })
    val lines = if (r.status == "failed") {
        listOf(trIfKnown("filmCrew.refProcessing.failed", { r.error.orEmpty() }, "reason" to (r.error ?: unknown)))
    } else listOfNotNull(
        if (r.failed > 0) trIfKnown("filmCrew.refProcessing.someFailed", { r.failedReason.orEmpty() }, "count" to r.failed, "reason" to (r.failedReason ?: unknown)) else null,
        r.identityError?.let { e -> trIfKnown("filmCrew.refProcessing.identityFailed", { e }, "reason" to e) },
    )
    val text = lines.filter { it.isNotBlank() }.joinToString(" ")
    if (text.isNotBlank()) Caption(text, if (r.status == "failed") MaterialTheme.colorScheme.error else GxStatus.working, modifier.padding(vertical = 4.dp))
}

/** CastTrainingNotes.TrainingOutcomeNotice */
@Composable
private fun TrainingOutcome(s: CastSubjectDto) {
    if (s.trainingStatus == "failed" && !s.trainingError.isNullOrBlank()) {
        Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(MaterialTheme.colorScheme.errorContainer).padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(tr("cast.trainingData.failed"), style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.onErrorContainer)
            Text(s.display?.trainingError ?: s.trainingError.orEmpty(), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onErrorContainer)
            Caption(tr("cast.trainingData.failedHelp"), MaterialTheme.colorScheme.onErrorContainer)
        }
    } else if (s.trainingStatus == "trained" && s.trainingNote == "lora_saved_worker_stopped") {
        Notice(tr("cast.trainingData.noteLoraSavedWorkerStopped"))
    }
}

/** CastTrainingNotes.SmokeIdentityNotice */
@Composable
private fun SmokeIdentity(s: CastSubjectDto) {
    val smoke = s.smokeIdentity ?: return
    if (!smoke.ok) return
    if (smoke.current == false) {
        if (s.loraPath != null) Caption(tr("cast.generate.identityNotMeasuredReason", "reason" to tr("cast.generate.identityNoRenderForLora")))
        return
    }
    val measured = smoke.score
    if (smoke.status == "measured" && measured != null) {
        val score = "%.2f".format(measured)
        val text = if (smoke.family != null) tr("cast.generate.smokeScoreFamily", "score" to score, "method" to smoke.method, "family" to smoke.family)
        else tr("cast.generate.smokeScore", "score" to score, "method" to smoke.method)
        Notice(text, if (measured >= (smoke.threshold ?: 0.75)) "success" else "warning")
        return
    }
    Caption(smoke.reason?.let { tr("cast.generate.identityNotMeasuredReason", "reason" to it) } ?: tr("cast.generate.identityNotMeasured"))
}

// ---------------------------------------------------------------------------------------------
// Generate

@Composable
private fun GenerateTab(s: CastSubjectDto, m: CastMemberState, vm: CastViewModel, nav: CastNav, top: @Composable () -> Unit) {
    val media = LocalMachineMedia.current
    val sheet = m.sheet
    val approved = m.approvedPending.size
    val done = sheet.count { it.status == "done" }
    val failed = sheet.count { it.status == "failed" }
    val total = sheet.size
    val anyPending = sheet.any { it.pending }
    val active = sheet.any { it.status == "generating" } || (m.settling && anyPending)
    val refCount = s.refImagePaths.size
    val lastTrained = s.lastTrainedImagePaths.size
    val pendingAmend = lastTrained > 0 && refCount + approved > lastTrained
    var confirmReplan by remember { mutableStateOf(false) }
    var confirmImported by remember { mutableStateOf(false) }
    var regen by remember { mutableStateOf<CastSampleDto?>(null) }
    var lightbox by remember { mutableStateOf<Int?>(null) }
    TabGrid("castGenerate") {
        full { top() }
        full {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                OutlinedButton(onClick = { if (approved > 0) confirmReplan = true else vm.plan() }, enabled = !m.planning && !m.busy, modifier = Modifier.testTag("planSheet")) {
                    Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp))
                    Text(when { m.planning -> tr("cast.generate.planning"); !s.bible.isNullOrBlank() -> tr("cast.generate.replan"); else -> tr("cast.generate.plan") })
                }
                Button(
                    onClick = { vm.generate() },
                    enabled = !m.busy && !m.planning && !m.generateActive && !anyPending && (sheet.isNotEmpty() || s.loraPath != null || !s.bible.isNullOrBlank() || m.samples.isNotEmpty()),
                    modifier = Modifier.testTag("generateSamples"),
                ) {
                    Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp))
                    Text(if (s.loraPath != null) tr("cast.generate.withLora") else tr("cast.generate.baseSheet"))
                }
                if (m.generateActive || anyPending) {
                    OutlinedButton(onClick = { vm.cancelGenerate() }, enabled = !m.busy) { Text(tr("cast.generate.cancel"), color = MaterialTheme.colorScheme.error) }
                }
                TextButton(onClick = { vm.approveAll() }, enabled = sheet.any { it.status == "done" }) { Text(tr("cast.generate.approveAll")) }
                Pill(tr("cast.generate.approvedCount", "approved" to approved, "total" to total), if (approved > 0) GxStatus.ok else MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        full {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val trigger = s.triggerWord?.takeIf { it.isNotBlank() } ?: s.name
                Caption(plainText(when {
                    s.loraPath != null && s.baseModelName != null -> tr("cast.generate.loraHelpWithBase", "trigger" to trigger, "base" to s.baseModelName)
                    s.loraPath != null -> tr("cast.generate.loraHelp", "trigger" to trigger)
                    else -> tr("cast.generate.baseHelp")
                }))
                if (refCount > 0 && !s.bibleVisionGrounded) Notice(plainText(if (s.bibleManualOverride) tr("cast.generate.manualEditWarning") else tr("cast.generate.mismatchWarning")), "warning")
                SmokeIdentity(s)
                if (total > 0) {
                    val line = when {
                        active -> tr("cast.generate.progressGenerating", "done" to done, "total" to total)
                        m.samples.any { it.status == "cancelled" } && done < total ->
                            if (failed > 0) tr("cast.generate.progressCancelledFailed", "done" to done, "total" to total, "failed" to failed)
                            else tr("cast.generate.progressCancelled", "done" to done, "total" to total)
                        done == 0 -> tr("cast.generate.progressPlanned", "total" to total)
                        done < total -> if (failed > 0) tr("cast.generate.progressPartialFailed", "done" to done, "total" to total, "failed" to failed)
                            else tr("cast.generate.progressPartial", "done" to done, "total" to total)
                        else -> tr("cast.generate.progressDone", "total" to total)
                    }
                    Row { Caption(line, modifier = Modifier.weight(1f)); Caption("$done/$total") }
                    if (active && done == 0) LinearProgressIndicator(Modifier.fillMaxWidth()) else LinearProgressIndicator({ done.toFloat() / total }, Modifier.fillMaxWidth())
                }
            }
        }
        if (sheet.isEmpty()) {
            full {
                Text(
                    plainText(if (m.samples.any { it.promotedToTraining }) tr("cast.generate.allPromoted") else tr("cast.generate.emptySheet")),
                    Modifier.fillMaxWidth().padding(vertical = 24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        } else {
            itemsIndexed(sheet, key = { _, smp -> "smp-${smp.id}" }) { i, smp ->
                SampleCard(smp, s, media.loader?.let { smp.imageUrl?.let(media.model) }, onOpen = { lightbox = i }, onApprove = { vm.toggleApprove(smp) },
                    onRegen = { regen = smp }, onRemove = { vm.deleteSample(smp) }, onMake3d = { nav.make3d("${s.id}:${smp.id}") })
            }
        }
        full {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                HorizontalDivider(Modifier.padding(vertical = 6.dp))
                Button(onClick = { if (s.importedLora) confirmImported = true else vm.train() }, enabled = !m.busy && !s.training && approved > 0,
                    colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.secondary)) {
                    Text(when { s.training -> tr("cast.trainingData.training"); pendingAmend -> tr("cast.trainingData.trainAmend"); else -> tr("cast.trainingData.train") })
                }
                Caption(if (approved == 0) tr("cast.generate.approveToTrain")
                    else tr("cast.generate.trainsOn", "images" to tr("cast.trainingSetImages", "count" to refCount), "samples" to tr("cast.generate.approvedSamples", "count" to approved)))
            }
        }
    }
    if (confirmReplan) {
        AlertDialog(
            onDismissRequest = { confirmReplan = false },
            text = { Text(tr("cast.generate.replanConfirm", "count" to approved)) },
            confirmButton = { TextButton(onClick = { confirmReplan = false; vm.plan() }, modifier = Modifier.testTag("confirmReplan")) { Text(tr("cast.generate.replan")) } },
            dismissButton = { TextButton(onClick = { confirmReplan = false }) { Text(tr("cast.common.cancel")) } },
        )
    }
    if (confirmImported) ConfirmImported(onYes = { confirmImported = false; vm.train() }, onNo = { confirmImported = false })
    regen?.let { smp -> RegenDialog(smp, onSubmit = { p -> regen = null; vm.regenerate(smp.id, p) }, onClose = { regen = null }) }
    lightbox?.let { start -> Lightbox(sheet, start, s, vm, onRegen = { regen = it }, onClose = { lightbox = null }) }
}

/** CastMemberPage.sampleTrainStatus */
@Composable
private fun sampleTrainBadge(smp: CastSampleDto, s: CastSubjectDto): Pair<String, Color>? = when {
    smp.promotedToTraining -> tr("cast.trainStatus.trained") to GxStatus.ok
    !smp.approved || smp.status != "done" -> null
    s.training -> tr("cast.trainStatus.training") to GxStatus.working
    else -> tr("cast.trainStatus.approved") to MaterialTheme.colorScheme.primary
}

@Composable
private fun SampleCard(smp: CastSampleDto, s: CastSubjectDto, model: Any?, onOpen: () -> Unit, onApprove: () -> Unit, onRegen: () -> Unit, onRemove: () -> Unit, onMake3d: (() -> Unit)? = null) {
    val media = LocalMachineMedia.current
    Card(Modifier.fillMaxWidth().testTag("sample-${smp.id}")) {
        Box(Modifier.fillMaxWidth().aspectRatio(1f).background(MaterialTheme.colorScheme.surfaceContainerHigh).clickable(enabled = model != null, onClick = onOpen), contentAlignment = Alignment.Center) {
            val loader = media.loader
            if (model != null && loader != null) {
                AsyncImage(model = model, contentDescription = smp.angle ?: tr("cast.generate.sampleAlt", "number" to smp.index), imageLoader = loader, contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize())
            } else when (smp.status) {
                "generating" -> CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
                "pending" -> Caption(tr("cast.generate.queued"))
                "failed" -> Caption(tr("cast.generate.failedSample"), MaterialTheme.colorScheme.error)
                else -> Caption(smp.status.orEmpty())
            }
            sampleTrainBadge(smp, s)?.let { (t, c) ->
                Text(t, Modifier.align(Alignment.BottomStart).padding(5.dp).background(Color.Black.copy(alpha = 0.6f), RoundedCornerShape(50)).padding(horizontal = 6.dp, vertical = 1.dp),
                    style = MaterialTheme.typography.labelSmall, color = c)
            }
        }
        Column(Modifier.padding(start = 8.dp, end = 8.dp, top = 6.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(smp.angle ?: tr("cast.generate.shot", "number" to smp.index + 1), Modifier.weight(1f), style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Pill(smp.status.orEmpty(), statusColor(smp.status))
            }
            if (smp.angleState == "unverified") Pill(tr("cast.generate.angleUnverified"), GxStatus.working)
        }
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onApprove, modifier = Modifier.testTag("approve-${smp.id}")) {
                if (smp.approved) Icon(Icons.Outlined.CheckCircle, tr("cast.generate.approvedTooltip"), tint = GxStatus.ok)
                else Icon(Icons.Outlined.RadioButtonUnchecked, tr("cast.generate.approveTooltip"))
            }
            Spacer(Modifier.weight(1f))
            // Image to 3D is a web UI page; offered on an approved, finished sample as the page does.
            if (onMake3d != null && smp.approved && smp.status == "done" && com.guaardvark.mobile.i18n.LocalI18n.current.has("imageTo3d.makeFromSample")) {
                IconButton(onClick = onMake3d) { Icon(Icons.Outlined.ViewInAr, tr("imageTo3d.makeFromSample")) }
            }
            IconButton(onClick = onRegen, enabled = !smp.pending) { Icon(Icons.Outlined.Refresh, tr("cast.generate.regenerateTooltip")) }
            IconButton(onClick = onRemove) { Icon(Icons.Outlined.Close, tr("cast.generate.remove")) }
        }
    }
}

@Composable
private fun RegenDialog(smp: CastSampleDto, onSubmit: (String) -> Unit, onClose: () -> Unit) {
    var prompt by remember(smp.id) { mutableStateOf(smp.imagePrompt.orEmpty()) }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(tr("cast.regen.title")) },
        text = {
            OutlinedTextField(prompt, { prompt = it }, Modifier.fillMaxWidth().heightIn(min = 140.dp), label = { Text(tr("cast.regen.promptLabel")) },
                supportingText = { Text(tr("cast.regen.promptHelp")) })
        },
        confirmButton = { Button(onClick = { onSubmit(prompt) }, modifier = Modifier.testTag("submitRegen")) { Text(tr("cast.regen.submit")) } },
        dismissButton = { TextButton(onClick = onClose) { Text(tr("cast.common.cancel")) } },
    )
}

/** The enlarged viewer: swipe between the sheet's images, pinch to zoom, and approve or remove from it. */
@Composable
private fun Lightbox(sheet: List<CastSampleDto>, start: Int, s: CastSubjectDto, vm: CastViewModel, onRegen: (CastSampleDto) -> Unit, onClose: () -> Unit) {
    val media = LocalMachineMedia.current
    if (sheet.isEmpty()) {
        LaunchedEffect(Unit) { onClose() }
        return
    }
    val pager = rememberPagerState(initialPage = start.coerceIn(0, sheet.size - 1)) { sheet.size }
    var zoomed by remember { mutableStateOf(false) }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black).testTag("castLightbox")) {
            HorizontalPager(pager, Modifier.fillMaxSize(), userScrollEnabled = !zoomed) { page ->
                val smp = sheet[page]
                val loader = media.loader
                val url = smp.imageUrl
                if (url != null && loader != null) ZoomableImage(media.model(url), smp.angle ?: tr("cast.generate.sampleAlt", "number" to page + 1), loader, onZoomed = { zoomed = it })
                else Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Text(smp.status.orEmpty(), color = Color.Gray) }
            }
            IconButton(onClick = onClose, modifier = Modifier.align(Alignment.TopEnd).statusBarsPadding().padding(8.dp).background(Color.Black.copy(alpha = 0.45f), RoundedCornerShape(50))) {
                Icon(Icons.Outlined.Close, tr("cast.lightbox.close"), tint = Color.White)
            }
            val smp = sheet.getOrNull(pager.currentPage) ?: return@Box
            Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Color.Black.copy(alpha = 0.6f)).navigationBarsPadding().padding(horizontal = 12.dp, vertical = 8.dp)) {
                val badge = sampleTrainBadge(smp, s)?.first
                Text(
                    listOfNotNull("${pager.currentPage + 1}/${sheet.size}", smp.angle ?: tr("cast.generate.shot", "number" to pager.currentPage + 1), badge).joinToString(" · "),
                    color = Color.LightGray, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                smp.imagePrompt?.let { Text(it, color = Color.Gray, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis) }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = { vm.deleteSample(smp) }) { Icon(Icons.Outlined.Close, null, tint = Color.White); Spacer(Modifier.width(4.dp)); Text(tr("cast.lightbox.remove"), color = Color.White) }
                    TextButton(onClick = { onRegen(smp) }, enabled = !smp.pending) { Text(tr("cast.generate.regenerateMenu"), color = Color.White) }
                    Spacer(Modifier.weight(1f))
                    TextButton(onClick = { vm.toggleApprove(smp) }) {
                        Icon(if (smp.approved) Icons.Outlined.CheckCircle else Icons.Outlined.RadioButtonUnchecked, null, tint = if (smp.approved) GxStatus.ok else Color.White)
                        Spacer(Modifier.width(4.dp))
                        Text(if (smp.approved) tr("cast.lightbox.approved") else tr("cast.generate.approve"), color = if (smp.approved) GxStatus.ok else Color.White)
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Versions

/** The Import dialog's two bases; any other base shows by its id. */
private val BASE_MODEL_LABELS = mapOf("zimage-turbo" to "Z-Image Turbo", "flux-dev" to "FLUX.1 Dev")

@Composable
private fun VersionsTab(s: CastSubjectDto, m: CastMemberState, vm: CastViewModel, nav: CastNav, top: @Composable () -> Unit) {
    var importing by remember { mutableStateOf(false) }
    val groups = remember(s) { loraBaseGroups(s) }
    TabGrid("castVersions") {
        full { top() }
        full {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                SectionTitle(tr("cast.versions.title"))
                Text(plainText(tr("cast.versions.status", "status" to s.trainingStatus)))
                Text(if (s.loraPath != null) tr("cast.versions.defaultPath", "path" to (s.display?.loraPath ?: s.loraPath)) else plainText(tr("cast.versions.defaultPathNone")), style = MaterialTheme.typography.bodySmall)
                OutlinedButton(onClick = { importing = true }, enabled = !s.training, modifier = Modifier.testTag("importLora")) { Text(tr("cast.versions.import")) }
                if (s.training) Caption(tr("cast.versions.importBlocked"))
                else if (s.loraPath != null) Caption(tr("cast.versions.importHelp"))
            }
        }
        full {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                SectionTitle(tr("cast.versions.byBase"))
                m.makeDefaultError?.let { Notice(it.ifBlank { tr("cast.errors.makeDefaultFailed") }, "error") }
                if (groups.isEmpty()) Caption(tr("cast.versions.empty"))
                groups.forEach { g ->
                    OutlinedCard(Modifier.fillMaxWidth().testTag("base-${g.base}")) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(BASE_MODEL_LABELS[g.base] ?: g.base, style = MaterialTheme.typography.titleSmall)
                                if (g.isDefault) { Spacer(Modifier.width(8.dp)); Pill(tr("cast.versions.defaultChip"), MaterialTheme.colorScheme.primary) }
                                Spacer(Modifier.weight(1f))
                                if (!g.isDefault) TextButton(onClick = { vm.makeDefault(g.base) }, enabled = m.makingDefault != g.base) {
                                    Text(if (m.makingDefault == g.base) tr("cast.versions.setting") else tr("cast.versions.makeDefault"))
                                }
                            }
                            val source = if (g.current.source == "imported") tr("cast.versions.imported") else tr("cast.versions.trained")
                            Caption(g.current.triggerWord?.let { tr("cast.versions.versionLine", "version" to g.current.version, "source" to source, "trigger" to it) }
                                ?: tr("cast.versions.versionLineDefaultTrigger", "version" to g.current.version, "source" to source))
                            Caption(g.current.display?.loraPath ?: g.current.loraPath.orEmpty())
                        }
                    }
                }
            }
        }
        if (s.trainingStatus == "trained") full {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Caption(tr("cast.versions.useIn"))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    // Image Gen's cast characters are still in the web UI; Music Video and Video Gen are native.
                    TextButton(onClick = { nav.openWeb("/batch-images?character=${s.id}") }) { Text(tr("cast.versions.useInImages")) }
                    TextButton(onClick = { nav.openStudioTab("music-video") }) { Text(tr("cast.versions.useInMusicVideo")) }
                    TextButton(onClick = { nav.openStudioTab("video-gen") }) { Text(tr("cast.versions.useInVideo")) }
                }
            }
        }
    }
    if (importing) ImportSheet(m, vm, onClose = { importing = false; vm.clearImportError() })
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ImportSheet(m: CastMemberState, vm: CastViewModel, onClose: () -> Unit) {
    var base by rememberSaveable { mutableStateOf("zimage-turbo") }
    var trigger by rememberSaveable { mutableStateOf("") }
    var file by remember { mutableStateOf<Pair<Uri, String>?>(null) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri -> uri?.let { file = it to vm.staged(listOf(it)).first().name } }
    ModalBottomSheet(onDismissRequest = { if (!m.importBusy) onClose() }) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("importSheet"),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(tr("cast.versions.import"), style = MaterialTheme.typography.titleLarge)
            Caption(tr("cast.import.intro"))
            m.importError?.let { Notice(it.ifBlank { tr("cast.errors.importFailed") }, "error") }
            Text(tr("cast.import.baseModel"), style = MaterialTheme.typography.labelLarge)
            BASE_MODEL_LABELS.forEach { (id, label) ->
                Row(Modifier.fillMaxWidth().clickable { base = id }.heightIn(min = 44.dp), verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(base == id, { base = id }); Text(label)
                }
            }
            OutlinedTextField(trigger, { trigger = it }, Modifier.fillMaxWidth(), label = { Text(tr("cast.fields.triggerWord")) }, singleLine = true,
                supportingText = { Text(tr("cast.import.triggerHelp")) })
            OutlinedButton(onClick = { pick.launch(arrayOf("*/*")) }, enabled = !m.importBusy) { Text(file?.second ?: tr("cast.import.chooseFile"), maxLines = 1, overflow = TextOverflow.Ellipsis) }
            val wrongType = file?.second?.endsWith(".safetensors", ignoreCase = true) == false
            if (wrongType) Caption(tr("cast.import.chooseFile"), MaterialTheme.colorScheme.error)
            m.importProgress?.let { LinearProgressIndicator({ it }, Modifier.fillMaxWidth()) }
            Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onClose, enabled = !m.importBusy) { Text(tr("cast.common.cancel")) }
                Spacer(Modifier.width(8.dp))
                Button(
                    onClick = { file?.let { (u, _) -> vm.importLora(u, base, trigger, onClose) } },
                    enabled = !m.importBusy && file != null && !wrongType && trigger.isNotBlank(), modifier = Modifier.testTag("submitImport"),
                ) { Text(if (m.importBusy) tr("cast.import.importing") else tr("cast.import.submit")) }
            }
        }
    }
}
