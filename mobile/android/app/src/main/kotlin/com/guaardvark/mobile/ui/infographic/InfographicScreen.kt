package com.guaardvark.mobile.ui.infographic

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Casino
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.Preview
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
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
import com.guaardvark.mobile.net.BatchResultDto
import com.guaardvark.mobile.net.BatchSummaryDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.IMAGE_MAX_QUANTITY
import com.guaardvark.mobile.net.IMAGE_MAX_SEED
import com.guaardvark.mobile.net.ImageQueueRowDto
import com.guaardvark.mobile.net.InfographicAspect
import com.guaardvark.mobile.net.InfographicForm
import com.guaardvark.mobile.net.InfographicModelDto
import com.guaardvark.mobile.net.InfographicStyle
import com.guaardvark.mobile.net.InfographicText
import com.guaardvark.mobile.net.POLLABLE_BATCH_STATUSES
import com.guaardvark.mobile.net.TERMINAL_BATCH_STATUSES
import com.guaardvark.mobile.net.batchImagePath
import com.guaardvark.mobile.net.parseSeed
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.ZoomableImage
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia

/** Where the Infographic screen sends the person: the web UI page, a machine's key. */
data class InfographicNav(val openWeb: (String) -> Unit = {}, val addKey: () -> Unit = {})

/** The web UI path of the page this screen covers. */
const val INFOGRAPHIC_WEB_PATH = "/infographic"

/** Recent infographics shown before "Show more" (InfographicResultsCard.jsx HISTORY_PAGE). */
private const val HISTORY_PAGE = 12

@Composable
fun InfographicScreen(nav: InfographicNav, vm: InfographicViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val owner = LocalLifecycleOwner.current
    // The page polls only while it is mounted; the phone only while the screen is shown.
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setActive(true)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setActive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(true)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setActive(false) }
    }
    val media = rememberMachineMedia(state.machine?.id, vm.clientNow())
    androidx.compose.runtime.CompositionLocalProvider(LocalMachineMedia provides media) {
        InfographicContent(state, vm, nav)
    }
}

@Composable
private fun noticeText(n: InfoNotice): String = n.text ?: n.key?.let { tr(it, *n.args.toList().toTypedArray()) } ?: ""

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun InfographicContent(state: InfographicUiState, vm: InfographicViewModel, nav: InfographicNav) {
    val form = state.form
    var pickModel by rememberSaveable { mutableStateOf(false) }
    var viewer by rememberSaveable { mutableStateOf<Int?>(null) }
    var shown by rememberSaveable { mutableStateOf(HISTORY_PAGE) }
    Column(Modifier.fillMaxSize().imePadding()) {
        LazyColumn(
            Modifier.weight(1f).fillMaxWidth().testTag("infographic"),
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            state.refusal?.let { r -> item { RefusalNotice(r, nav.addKey) } }
            state.notice?.let { n ->
                item {
                    Card(
                        Modifier.fillMaxWidth().testTag("infographicNotice"),
                        colors = CardDefaults.cardColors(containerColor = if (n.error) MaterialTheme.colorScheme.errorContainer else MaterialTheme.colorScheme.surfaceContainerHigh),
                    ) {
                        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(noticeText(n), Modifier.weight(1f).padding(vertical = 8.dp), color = if (n.error) MaterialTheme.colorScheme.onErrorContainer else MaterialTheme.colorScheme.onSurface)
                            TextButton(onClick = vm::clearNotice) { Text(tr("common.dismiss")) }
                        }
                    }
                }
            }
            state.statusError?.takeIf { it !is GxError.Refused }?.let { e ->
                item { Text(errorText(e), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            }
            item { PromptSection(form, state, vm) }
            item { SettingsSection(form, state, vm, onPickModel = { pickModel = true }) }
            if (state.queue.isNotEmpty()) item { QueueSection(state.queue, vm) }
            state.currentBatchId?.let { id -> item { OpenBatch(id, state, vm, onOpenImage = { viewer = it }) } }
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(tr("images.infographic.recent"), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                    IconButton(onClick = { vm.refreshHistory() }) { Icon(Icons.Outlined.Refresh, tr("imagesBatch.history.refresh")) }
                }
            }
            if (state.history.isEmpty()) {
                item {
                    if (!state.historyLoaded) Row(verticalAlignment = Alignment.CenterVertically) { CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp) }
                    else Text(
                        if (state.currentBatchId != null) tr("images.infographic.noRecent") else tr("images.infographic.previewEmpty"),
                        Modifier.fillMaxWidth().padding(vertical = 16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
                        style = MaterialTheme.typography.bodyMedium, textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                    )
                }
            }
            items(state.history.take(shown), key = { it.batchId }) { b -> HistoryRow(b, b.batchId == state.currentBatchId, vm) }
            if (state.history.size > shown) {
                item {
                    TextButton(onClick = { shown += HISTORY_PAGE }, modifier = Modifier.fillMaxWidth()) {
                        Text(tr("imagesBatch.history.showMore", "count" to minOf(HISTORY_PAGE, state.history.size - shown)))
                    }
                }
            }
            item {
                TextButton(onClick = { nav.openWeb(INFOGRAPHIC_WEB_PATH) }, modifier = Modifier.testTag("infographicWeb")) {
                    Text(stringResource(R.string.infographic_more_in_web))
                }
            }
        }
        GenerateBar(state, vm)
    }
    if (pickModel) ModelPicker(state, onPick = { id -> vm.edit { it.copy(model = id) }; pickModel = false }, onManage = { pickModel = false; vm.openModels() }, onClose = { pickModel = false })
    if (state.modelsOpen) ModelsSheet(state, vm)
    state.preview?.let { PreviewSheet(it, vm) }
    val images = state.currentBatch?.images.orEmpty()
    viewer?.let { start ->
        val id = state.currentBatchId
        if (id != null && images.isNotEmpty()) {
            Viewer(id, state.currentBatch?.displayName, images, start.coerceIn(0, images.lastIndex), onUseSeed = { vm.useSeed(it); viewer = null }, onClose = { viewer = null })
        } else viewer = null
    }
}

// ---------------------------------------------------------------------------------------------
// Prompt

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PromptSection(form: InfographicForm, state: InfographicUiState, vm: InfographicViewModel) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            SingleChoiceSegmentedButtonRow(Modifier.weight(1f)) {
                SegmentedButton(!form.freeform, { vm.edit { it.copy(freeform = false) } }, SegmentedButtonDefaults.itemShape(0, 2), Modifier.testTag("modeStructured")) {
                    Text(tr("images.infographic.structured"))
                }
                SegmentedButton(form.freeform, { vm.edit { it.copy(freeform = true) } }, SegmentedButtonDefaults.itemShape(1, 2), Modifier.testTag("modeFreeform")) {
                    Text(tr("images.infographic.freeform"))
                }
            }
        }
        Text(tr("images.infographic.intro"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (!form.freeform) {
            OutlinedTextField(
                form.title, { v -> vm.edit { it.copy(title = v.take(90)) } }, Modifier.fillMaxWidth().testTag("infoTitle"), singleLine = true,
                label = { Text(tr("images.infographic.titleLabel")) }, placeholder = { Text(tr("images.infographic.titlePlaceholder"), maxLines = 1, overflow = TextOverflow.Ellipsis) },
            )
            OutlinedTextField(
                form.scene, { v -> vm.edit { it.copy(scene = v) } }, Modifier.fillMaxWidth().heightIn(min = 120.dp).testTag("infoScene"),
                label = { Text(tr("images.infographic.sceneLabel")) }, placeholder = { Text(tr("images.infographic.scenePlaceholder"), maxLines = 4, overflow = TextOverflow.Ellipsis) },
                minLines = 3,
            )
            OutlinedTextField(
                form.callouts, { v -> vm.edit { it.copy(callouts = v) } }, Modifier.fillMaxWidth().testTag("infoCallouts"),
                label = { Text(tr("images.infographic.calloutsLabel")) }, placeholder = { Text(tr("images.infographic.calloutsPlaceholder"), maxLines = 3) },
                supportingText = { Text(tr("images.infographic.calloutsHelp")) }, minLines = 2, maxLines = 6,
            )
            OutlinedTextField(
                form.footer, { v -> vm.edit { it.copy(footer = v.take(140)) } }, Modifier.fillMaxWidth().testTag("infoFooter"), singleLine = true,
                label = { Text(tr("images.infographic.footerLabel")) }, placeholder = { Text(tr("images.infographic.footerPlaceholder"), maxLines = 1, overflow = TextOverflow.Ellipsis) },
            )
            OutlinedTextField(
                form.hashtags, { v -> vm.edit { it.copy(hashtags = v) } }, Modifier.fillMaxWidth().testTag("infoHashtags"), singleLine = true,
                label = { Text(tr("images.infographic.hashtagsLabel")) }, placeholder = { Text(tr("images.infographic.hashtagsPlaceholder"), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                supportingText = { Text(tr("images.infographic.hashtagsHelp")) },
            )
        } else {
            OutlinedTextField(
                form.rawPrompt, { v -> vm.edit { it.copy(rawPrompt = v) } }, Modifier.fillMaxWidth().heightIn(min = 200.dp).testTag("infoFreeform"),
                label = { Text(tr("images.infographic.freeformLabel")) }, placeholder = { Text(tr("images.infographic.freeformPlaceholder"), maxLines = 6, overflow = TextOverflow.Ellipsis) },
                minLines = 6,
            )
        }
        // What will be lettered, and the prompt it becomes.
        val lettered = InfographicText.lettered(form)
        val summary = if (!form.freeform) {
            val parts = listOfNotNull(
                tr("images.infographic.lettered.title").takeIf { lettered.title },
                tr("images.infographic.lettered.labels", "count" to lettered.labels).takeIf { lettered.labels > 0 },
                tr("images.infographic.lettered.footer").takeIf { lettered.footer },
                tr("images.infographic.lettered.hashtags", "count" to lettered.hashtags).takeIf { lettered.hashtags > 0 },
            )
            when {
                parts.isNotEmpty() -> tr("images.infographic.lettered.summary", "parts" to parts.joinToString(" · "))
                form.scene.isNotBlank() -> tr("images.infographic.lettered.none")
                else -> tr("images.infographic.blocked.noScene")
            }
        } else {
            val quoted = InfographicText.quotedTextCount(form.rawPrompt)
            if (quoted > 0) tr("images.infographic.quoted", "count" to quoted) else tr("images.infographic.quotedNone")
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(summary, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (!form.freeform) {
                TextButton(onClick = { vm.openPreview() }, enabled = form.scene.isNotBlank(), modifier = Modifier.testTag("infoPreview")) {
                    Icon(Icons.Outlined.Preview, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(tr("images.infographic.preview.open"), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        // More labels than the chosen model keeps apart: say so, offer one that does.
        val crowded = if (!form.freeform) InfographicText.crowded(state.status?.models.orEmpty(), form.model, lettered.labels) else null
        crowded?.let { c ->
            Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
                Column(Modifier.padding(12.dp)) {
                    Text(tr("images.infographic.crowded", "model" to c.model.shown, "limit" to c.limit), color = MaterialTheme.colorScheme.onTertiaryContainer, style = MaterialTheme.typography.bodySmall)
                    c.alternative?.let { alt ->
                        TextButton(onClick = { vm.edit { it.copy(model = alt.id) } }) { Text(tr("images.infographic.crowdedSwitch", "model" to alt.shown)) }
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Settings

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SettingsSection(form: InfographicForm, state: InfographicUiState, vm: InfographicViewModel, onPickModel: () -> Unit) {
    val installed = state.installed
    val chosen = installed.firstOrNull { it.id == form.model }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("layout.board.cards.settings"), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                TextButton(onClick = vm::resetSettings, enabled = !state.queuing) { Text(tr("layout.savedSettings.reset")) }
            }
            // Model: the picker, with the dialog that installs the others.
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(
                    Modifier.weight(1f).clip(RoundedCornerShape(12.dp)).clickable(enabled = state.status?.models?.isNotEmpty() == true, role = Role.Button, onClick = onPickModel)
                        .padding(vertical = 6.dp, horizontal = 4.dp).testTag("infoModel"),
                ) {
                    Text(tr("images.infographic.model"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(chosen?.shown ?: if (state.status == null) "…" else "—", style = MaterialTheme.typography.bodyLarge)
                    chosen?.licenseNote?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary) }
                }
                IconButton(onClick = vm::openModels, modifier = Modifier.testTag("infoManageModels")) { Icon(Icons.Outlined.Tune, tr("images.infographic.manageModels")) }
            }
            chosen?.description?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            // Nothing can render without a model: say it here, with the way to get one.
            if (state.status != null && installed.isEmpty()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(tr("images.infographic.noModelShort"), Modifier.weight(1f), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(onClick = vm::openModels) { Text(tr("images.infographic.installModel")) }
                }
            }

            Text(tr("images.infographic.style"), style = MaterialTheme.typography.labelLarge)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                InfographicStyle.entries.forEach { s ->
                    val full = tr("options.infographic.styles.${s.key}")
                    FilterChip(
                        form.style == s.wire, { vm.edit { it.copy(style = s.wire) } },
                        label = { Text(tr("options.infographic.styleShort.${s.key}")) },
                        modifier = Modifier.semantics { contentDescription = full }.testTag("style-${s.wire}"),
                    )
                }
            }

            Text(tr("images.infographic.aspect"), style = MaterialTheme.typography.labelLarge)
            val aspect = InfographicAspect.of(form.aspect)
            FlowRow(Modifier.selectableGroup(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                InfographicAspect.entries.forEach { a -> ShapeTile(a, a == aspect) { vm.edit { it.copy(aspect = a.wire) } } }
            }
            val size = chosen?.canvas?.get(aspect.wire)
            val name = tr("options.infographic.aspectNames.${aspect.key}")
            Text(
                if (size != null && size.size == 2) tr("images.infographic.shapeLine", "name" to name, "width" to size[0], "height" to size[1]) else name,
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(tr("options.infographic.aspectUses.${aspect.key}"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)

            // Count and seed.
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(tr("images.infographic.quantity"), Modifier.weight(1f), style = MaterialTheme.typography.labelLarge)
                OutlinedButton(onClick = { vm.edit { it.copy(quantity = it.quantity - 1) } }, enabled = form.quantity > 1, modifier = Modifier.size(44.dp), contentPadding = PaddingValues(0.dp)) { Text("−") }
                Text(form.quantity.toString(), Modifier.width(36.dp).testTag("infoQuantity"), textAlign = androidx.compose.ui.text.style.TextAlign.Center, style = MaterialTheme.typography.titleMedium)
                OutlinedButton(onClick = { vm.edit { it.copy(quantity = it.quantity + 1) } }, enabled = form.quantity < IMAGE_MAX_QUANTITY, modifier = Modifier.size(44.dp), contentPadding = PaddingValues(0.dp)) { Text("+") }
            }
            val typed = parseSeed(form.seedText)
            val tooLarge = typed == null && form.seedText.isNotBlank()
            OutlinedTextField(
                form.seedText, { v -> vm.edit { it.copy(seedText = v.filter(Char::isDigit).take(IMAGE_MAX_SEED.toString().length)) } },
                Modifier.fillMaxWidth().testTag("infoSeed"), singleLine = true, isError = tooLarge,
                label = { Text(tr("imagesBatch.seed.label")) }, placeholder = { Text(tr("imagesBatch.seed.placeholder")) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                supportingText = {
                    Text(
                        when {
                            tooLarge -> tr("imagesBatch.seed.tooLarge", "max" to IMAGE_MAX_SEED)
                            typed == null -> tr("images.infographic.seedBlank")
                            else -> tr("imagesBatch.seed.fixed", "seed" to typed)
                        },
                    )
                },
            )
        }
    }
}

/** One aspect as a choice: the shape drawn to proportion over its ratio. */
@Composable
private fun ShapeTile(a: InfographicAspect, on: Boolean, onPick: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val side = 22.dp
    val w = if (a.ratio >= 1f) side else side * a.ratio
    val h = if (a.ratio >= 1f) side / a.ratio else side
    val name = tr("options.infographic.aspectNames.${a.key}")
    Column(
        Modifier.size(width = 58.dp, height = 56.dp)
            .background(if (on) colors.primary.copy(alpha = 0.18f) else Color.Transparent, RoundedCornerShape(8.dp))
            .border(1.dp, if (on) colors.primary.copy(alpha = 0.6f) else colors.outlineVariant, RoundedCornerShape(8.dp))
            .selectable(selected = on, role = Role.RadioButton, onClick = onPick)
            .semantics { contentDescription = "$name ${a.wire}" }
            .padding(4.dp).testTag("aspect-${a.wire}"),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.SpaceBetween,
    ) {
        Box(Modifier.weight(1f), contentAlignment = Alignment.Center) {
            Box(Modifier.size(w, h).border(1.5.dp, if (on) colors.onSurface else colors.onSurfaceVariant, RoundedCornerShape(2.dp)))
        }
        Text(a.wire, style = MaterialTheme.typography.labelSmall, color = if (on) colors.onSurface else colors.onSurfaceVariant)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ModelPicker(state: InfographicUiState, onPick: (String) -> Unit, onManage: () -> Unit, onClose: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onClose) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 16.dp).testTag("modelPicker")) {
            Text(tr("images.infographic.model"), style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.size(8.dp))
            state.status?.models.orEmpty().forEach { m ->
                Row(
                    Modifier.fillMaxWidth().selectable(selected = m.id == state.form.model, enabled = m.installed, role = Role.RadioButton) { onPick(m.id) }
                        .heightIn(min = 56.dp).padding(vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    androidx.compose.material3.RadioButton(m.id == state.form.model, null, enabled = m.installed)
                    Spacer(Modifier.width(8.dp))
                    Column(Modifier.weight(1f)) {
                        Text(m.shown, color = if (m.installed) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant)
                        if (!m.installed) Text(tr("images.infographic.notInstalled"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        m.licenseNote?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary) }
                    }
                }
            }
            TextButton(onClick = onManage) {
                Icon(Icons.Outlined.Tune, null, Modifier.size(18.dp))
                Spacer(Modifier.width(6.dp))
                Text(tr("images.infographic.manageModels"))
            }
            Spacer(Modifier.size(12.dp))
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Generate

@Composable
private fun GenerateBar(state: InfographicUiState, vm: InfographicViewModel) {
    val blocked = state.blocked
    val label = when {
        state.queuing -> tr("images.infographic.queuing")
        state.activeCount > 0 -> tr("images.infographic.addToQueue")
        state.form.quantity > 1 -> tr("images.infographic.generateCount", "count" to state.form.quantity)
        else -> tr("images.shared.generate")
    }
    HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp)) {
        if (blocked != null && state.status != null) {
            Text(tr(blocked), Modifier.padding(bottom = 4.dp).testTag("infoBlocked"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (state.activeCount > 0) {
                Text(tr("imagesBatch.queue.active", "count" to state.activeCount), Modifier.padding(end = 10.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.tertiary)
            }
            Button(onClick = { vm.generate() }, enabled = !state.queuing && blocked == null, modifier = Modifier.weight(1f).testTag("infoGenerate")) {
                if (state.queuing) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                else Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(label)
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Queue, the open batch, recent

@Composable
private fun QueueSection(queue: List<ImageQueueRowDto>, vm: InfographicViewModel) {
    var stopFor by remember { mutableStateOf<String?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(tr("imagesBatch.queue.title"), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
            if (queue.any { it.status in TERMINAL_BATCH_STATUSES }) TextButton(onClick = vm::clearCompleted) { Text(tr("imagesBatch.queue.clearCompleted")) }
        }
        queue.forEachIndexed { i, q ->
            val done = q.completed + q.failed
            Card(
                Modifier.fillMaxWidth().testTag("queue-${q.batchId}"),
                colors = CardDefaults.cardColors(containerColor = if (q.isRunning) MaterialTheme.colorScheme.secondaryContainer else MaterialTheme.colorScheme.surfaceContainer),
            ) {
                Column(Modifier.padding(start = 12.dp, top = 6.dp, bottom = 8.dp, end = 4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("#${i + 1}", style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace)
                        Spacer(Modifier.width(10.dp))
                        Column(Modifier.weight(1f)) {
                            Text(q.displayName ?: q.batchId, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                            Text(
                                listOfNotNull(
                                    if (q.failed > 0) tr("imagesBatch.queue.progressFailed", "done" to done, "total" to q.total, "failed" to q.failed)
                                    else tr("imagesBatch.queue.progress", "done" to done, "total" to q.total),
                                    tr("imagesBatch.queue.infographic").takeIf { q.kind == "infographic" },
                                    q.status.uppercase(),
                                ).joinToString(" · "),
                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            q.gpuWaitReason?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary) }
                        }
                        if (q.status in POLLABLE_BATCH_STATUSES) {
                            // Stopping a batch that is rendering asks first; one still waiting leaves the queue at once.
                            IconButton(onClick = { if (q.status == "running") stopFor = q.batchId else vm.cancel(q.batchId) }, modifier = Modifier.testTag("stopBatch-${q.batchId}")) {
                                Icon(Icons.Outlined.Close, if (q.status == "running") tr("imagesBatch.queue.cancelRunning") else tr("imagesBatch.queue.remove"))
                            }
                        }
                    }
                    if (q.status == "running") {
                        LinearProgressIndicator(progress = { if (q.total > 0) done.toFloat() / q.total else 0f }, modifier = Modifier.fillMaxWidth().padding(top = 6.dp, end = 8.dp))
                    }
                }
            }
        }
    }
    stopFor?.let { id ->
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { stopFor = null },
            text = { Text(stringResource(R.string.batch_stop_question)) },
            confirmButton = { TextButton(onClick = { vm.cancel(id); stopFor = null }, modifier = Modifier.testTag("confirmStopBatch")) { Text(stringResource(R.string.work_stop), color = MaterialTheme.colorScheme.error) } },
            dismissButton = { TextButton(onClick = { stopFor = null }) { Text(stringResource(R.string.work_keep_going)) } },
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun OpenBatch(id: String, state: InfographicUiState, vm: InfographicViewModel, onOpenImage: (Int) -> Unit) {
    val b = state.currentBatch
    val total = b?.total ?: 0
    val failed = b?.failed ?: 0
    val done = (b?.completed ?: 0) + failed
    val running = b == null || b.running
    val images = b?.images.orEmpty()
    val pending = if (b != null && running) (total - done).coerceAtLeast(0) else 0
    val ratio = InfographicAspect.of(b?.aspect).ratio
    val media = LocalMachineMedia.current
    Card(Modifier.fillMaxWidth().testTag("openBatch")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(b?.displayName ?: id, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
                    if (b != null) {
                        Text(
                            listOfNotNull(
                                tr("images.infographic.progress", "done" to done, "total" to total),
                                tr("images.infographic.failedCount", "count" to failed).takeIf { failed > 0 },
                            ).joinToString(" · "),
                            style = MaterialTheme.typography.labelMedium, color = if (failed > 0) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                if (b != null && !running && b.retryData != null) {
                    TextButton(onClick = { vm.adjustRetry(id) }) { Text(tr("images.batchCard.adjustRetry")) }
                }
                IconButton(onClick = vm::closeBatch) { Icon(Icons.Outlined.Close, tr("images.infographic.closeBatch")) }
            }
            if (running) {
                if (total > 0) LinearProgressIndicator(progress = { done.toFloat() / total }, modifier = Modifier.fillMaxWidth())
                else LinearProgressIndicator(Modifier.fillMaxWidth())
                val modelName = state.status?.models?.firstOrNull { it.id == b?.model }?.shown ?: b?.model ?: state.installed.firstOrNull { it.id == state.form.model }?.shown ?: state.form.model
                Text(
                    if (b?.status == "running") tr("images.infographic.generatingHint", "model" to modelName) else tr("images.infographic.waiting"),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                b?.gpuWaitReason?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary) }
            }
            if (b != null && !running) {
                (b.failure?.message ?: b.error)?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                b.failure?.action?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            }
            // One picture gets the card's width; more share two columns.
            val tiles = images.size + pending
            val columns = if (tiles <= 1) 1 else 2
            val cells: List<Int?> = images.indices.map { it } + List(pending) { null }
            cells.chunked(columns).forEach { row ->
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    row.forEach { idx ->
                        Box(
                            Modifier.weight(1f).aspectRatio(ratio).background(MaterialTheme.colorScheme.surfaceContainerHighest, RoundedCornerShape(8.dp))
                                .then(if (idx != null) Modifier.clickable(role = Role.Button) { onOpenImage(idx) } else Modifier),
                            contentAlignment = Alignment.Center,
                        ) {
                            val loader = media.loader
                            if (idx != null && loader != null) {
                                val r = images[idx]
                                AsyncImage(
                                    model = media.model(batchImagePath(id, r.imagePath!!, thumbnail = columns > 1)), contentDescription = tr("images.infographic.resultAlt"),
                                    imageLoader = loader, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize(),
                                )
                                r.seed?.let { seed ->
                                    Text(
                                        tr("images.infographic.seed", "seed" to seed),
                                        Modifier.align(Alignment.BottomStart).padding(4.dp).background(Color(0xB3000000), RoundedCornerShape(4.dp)).padding(horizontal = 4.dp),
                                        color = Color.White, style = MaterialTheme.typography.labelSmall,
                                    )
                                }
                            } else if (idx == null) {
                                CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                            }
                        }
                    }
                    if (row.size < columns) Spacer(Modifier.weight(1f))
                }
            }
        }
    }
}

@Composable
private fun HistoryRow(b: BatchSummaryDto, open: Boolean, vm: InfographicViewModel) {
    val media = LocalMachineMedia.current
    var menu by remember { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().clickable(role = Role.Button) { vm.openBatch(b.batchId) }
            .background(if (open) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent, RoundedCornerShape(8.dp))
            .heightIn(min = 64.dp).padding(vertical = 6.dp, horizontal = 4.dp).testTag("recent-${b.batchId}"),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(56.dp).background(MaterialTheme.colorScheme.surfaceContainerHigh, RoundedCornerShape(6.dp)), contentAlignment = Alignment.Center) {
            val loader = media.loader
            val thumb = b.thumbnailPath
            if (thumb != null && loader != null) {
                AsyncImage(model = media.model(thumb), contentDescription = tr("images.batchCard.previewAlt"), imageLoader = loader, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
            } else Icon(Icons.Outlined.AutoAwesome, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f)) {
            Text(b.displayName ?: tr("images.batchCard.fallbackName", "id" to b.batchId), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
            Text(
                listOfNotNull(formatDate(b.startTime), b.status, tr("images.shared.imageCount", "count" to b.completed)).joinToString(" · "),
                style = MaterialTheme.typography.labelSmall,
                color = if (b.status == "error") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Outlined.MoreVert, tr("images.batchCard.browse")) }
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem(text = { Text(tr("images.batchCard.loadBatch")) }, onClick = { menu = false; vm.openBatch(b.batchId) })
                if (b.canRetry) DropdownMenuItem(text = { Text(tr("images.batchCard.adjustRetry")) }, onClick = { menu = false; vm.adjustRetry(b.batchId) })
                DropdownMenuItem(text = { Text(tr("images.batchCard.clearFromList")) }, onClick = { menu = false; vm.hideBatch(b.batchId) })
            }
        }
    }
}

/** formatDate: short month and day, then the time, in the phone's language. */
private fun formatDate(iso: String?): String? {
    iso ?: return null
    return runCatching {
        val t = java.time.LocalDateTime.parse(iso.take(19))
        t.format(java.time.format.DateTimeFormatter.ofLocalizedDateTime(java.time.format.FormatStyle.SHORT))
    }.getOrNull() ?: iso
}

// ---------------------------------------------------------------------------------------------
// Sheets: the prompt preview and the models dialog

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PreviewSheet(p: PreviewState, vm: InfographicViewModel) {
    ModalBottomSheet(onDismissRequest = vm::closePreview) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 16.dp).testTag("previewSheet"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(tr("images.infographic.preview.title"), style = MaterialTheme.typography.titleMedium)
            if (p.loading) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
            p.error?.let { Text(tr("images.infographic.preview.failed", "error" to it), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            p.data?.let { d ->
                Text(
                    if (d.modelName != null) tr("images.infographic.preview.meta", "model" to d.modelName, "width" to d.width, "height" to d.height) else tr("images.infographic.noModelShort"),
                    style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                androidx.compose.foundation.text.selection.SelectionContainer {
                    Text(
                        d.prompt, Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainerHigh, RoundedCornerShape(8.dp)).padding(12.dp),
                        fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
            Row {
                if (p.data?.prompt?.isNotEmpty() == true) TextButton(onClick = vm::editPreviewAsFreeform) { Text(tr("images.infographic.preview.editFreeform")) }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = vm::closePreview) { Text(tr("dialogs.shared.close")) }
            }
            Spacer(Modifier.size(8.dp))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ModelsSheet(state: InfographicUiState, vm: InfographicViewModel) {
    val dl = state.download
    ModalBottomSheet(onDismissRequest = vm::closeModels) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 16.dp).testTag("modelsSheet"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(tr("models.infographicModels.title"), style = MaterialTheme.typography.titleMedium)
            Text(tr("models.infographicModels.intro"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (dl?.isDownloading == true) Text(tr("models.shared.continuesInBackground"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            state.modelsError?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            val models = state.models
            when {
                models == null -> Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
                models.isEmpty() && state.modelsError == null -> Text(tr("models.infographicModels.noAssets"), color = MaterialTheme.colorScheme.onSurfaceVariant)
                else -> models.forEach { m -> ModelInstallRow(m, dl, vm) }
            }
            Row {
                Spacer(Modifier.weight(1f))
                TextButton(onClick = vm::closeModels) { Text(tr("dialogs.shared.close")) }
            }
            Spacer(Modifier.size(8.dp))
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ModelInstallRow(m: InfographicModelDto, dl: com.guaardvark.mobile.net.ModelDownloadDto?, vm: InfographicViewModel) {
    val isThis = dl?.isDownloading == true && dl.currentModel == m.id
    Column(Modifier.fillMaxWidth().padding(vertical = 6.dp).testTag("installRow-${m.id}"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.AutoAwesome, null, tint = if (m.installed) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.width(10.dp))
            Text(m.shown, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
            when {
                isThis -> {}
                m.installed -> AssistChip(onClick = {}, label = { Text(tr("models.shared.installed")) }, leadingIcon = { Icon(Icons.Outlined.CheckCircle, null, Modifier.size(16.dp)) })
                else -> OutlinedButton(onClick = { vm.install(m) }, enabled = dl?.isDownloading != true, modifier = Modifier.testTag("install-${m.id}")) { Text(tr("dialogs.shared.install")) }
            }
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            m.sizeGb?.let { Text("$it GB", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            if (!m.default) Text(tr("models.infographicModels.chooseOnTab"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        m.description?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        m.licenseNote?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary) }
        if (isThis && dl != null) {
            Text(
                if (dl.status == "starting") tr("models.shared.starting") else tr("models.shared.progressSpeed", "progress" to dl.progress.toInt(), "speed" to dl.speedMbps),
                style = MaterialTheme.typography.labelMedium,
            )
            if (dl.progress > 0) LinearProgressIndicator(progress = { (dl.progress / 100).toFloat() }, modifier = Modifier.fillMaxWidth())
            else LinearProgressIndicator(Modifier.fillMaxWidth())
            Text(String.format(java.util.Locale.ROOT, "%.2f / %.2f GB", dl.downloadedGb, dl.totalGb), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
    }
}

// ---------------------------------------------------------------------------------------------
// Full-screen viewer

/** ImageLightbox on the phone: the batch's pictures, swiped, pinch to zoom, and Use seed. */
@Composable
private fun Viewer(batchId: String, name: String?, images: List<BatchResultDto>, start: Int, onUseSeed: (Long) -> Unit, onClose: () -> Unit) {
    val media = LocalMachineMedia.current
    val loader = media.loader ?: return
    val pager = rememberPagerState(initialPage = start) { images.size }
    var zoomed by remember { mutableStateOf(false) }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black).testTag("infoViewer")) {
            HorizontalPager(pager, Modifier.fillMaxSize(), userScrollEnabled = !zoomed, key = { images[it].promptId ?: it.toString() }) { page ->
                val r = images[page]
                ZoomableImage(media.model(batchImagePath(batchId, r.imagePath!!)), tr("images.infographic.resultAlt"), loader, onZoomed = { zoomed = it })
            }
            val r = images[pager.currentPage.coerceIn(0, images.lastIndex)]
            Row(Modifier.fillMaxWidth().statusBarsPadding().padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onClose) { Icon(Icons.Outlined.Close, tr("dialogs.shared.close"), tint = Color.White) }
                Column(Modifier.weight(1f)) {
                    Text(r.title ?: name ?: r.fileName, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
                    if (images.size > 1) Text("${pager.currentPage + 1} / ${images.size}", color = Color.White.copy(alpha = 0.7f), style = MaterialTheme.typography.labelSmall)
                }
            }
            r.seed?.let { seed ->
                Row(Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(16.dp)) {
                    Button(onClick = { onUseSeed(seed) }, modifier = Modifier.testTag("useSeed")) {
                        Icon(Icons.Outlined.Casino, null, Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text(tr("images.lightbox.useSeed", "seed" to seed))
                    }
                }
            }
        }
    }
}
