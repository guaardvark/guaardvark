package com.guaardvark.mobile.ui.create

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import androidx.compose.material.icons.filled.Close
import androidx.compose.ui.text.style.TextOverflow
import androidx.core.net.toUri
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import com.guaardvark.mobile.ui.gallery.MediaStrip
import com.guaardvark.mobile.ui.gallery.KitItem
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.net.thumbnailPath
import com.guaardvark.mobile.net.downloadPath
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.PhotoCamera
import androidx.compose.material.icons.outlined.PhotoLibrary
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.InputChip
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.hilt.navigation.compose.hiltViewModel
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.isDemo
import com.guaardvark.mobile.notify.LongJobService
import com.guaardvark.mobile.notify.Notifier
import com.guaardvark.mobile.ui.home.RatePrompt
import kotlinx.coroutines.launch
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.CreateFailure
import com.guaardvark.mobile.pair.granted
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.IMAGE_MAX_QUANTITY
import com.guaardvark.mobile.net.ImageOptions
import com.guaardvark.mobile.net.SoundKind
import com.guaardvark.mobile.net.SoundOptions
import com.guaardvark.mobile.net.songFormatOffered
import com.guaardvark.mobile.net.VideoOptions
import com.guaardvark.mobile.net.buildPrompts
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import java.io.File

/** Where a create screen sends the person: Media, Activity, a web UI page, a machine's key. */
data class CreateNav(
    val openMedia: () -> Unit = {},
    val openActivity: () -> Unit = {},
    val openWeb: (String) -> Unit = {},
    val addKey: () -> Unit = {},
)

/**
 * True once after the Plus opened a create screen, so the keyboard comes up for the
 * prompt. The same screen reached from a menu or a tab leaves the keyboard down and
 * the options in view.
 */
val LocalFocusPromptOnce = androidx.compose.runtime.staticCompositionLocalOf<() -> Boolean> { { false } }

/** The calls the shared layout makes on its view model. */
data class CommonActions(
    val prompt: (String) -> Unit = {},
    val generate: () -> Unit = {},
    val startPlugin: (String) -> Unit = {},
    /** Install ComfyUI on the machine, then run what was refused for the lack of it. */
    val installComfyui: (then: () -> Unit) -> Unit = {},
    val dismiss: () -> Unit = {},
    val cancel: (String) -> Unit = {},
    val dismissTracked: (String) -> Unit = {},
    val refresh: () -> Unit = {},
    /** A failed card's Try again: its prompt back in the box, sent again. */
    val retry: (Tracked) -> Unit = {},
)

private val PLUGIN_NAMES = mapOf("comfyui" to "ComfyUI", "audio_foundry" to "Audio Foundry", "upscaling" to "Upscaling")

fun pluginName(id: String) = PLUGIN_NAMES[id] ?: id

/**
 * Every create screen's shape: a large prompt box with the keyboard up, one
 * Generate button, and everything else behind Options. [above] sits over the
 * prompt (Song's kind), [below] between it and Generate (photos, notices), and
 * the jobs this screen started follow under it.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CreateLayout(
    common: CreateCommon,
    actions: CommonActions,
    nav: CreateNav,
    promptLabel: String,
    canGenerate: Boolean,
    generateLabel: String = tr("images.shared.generate"),
    busy: Boolean = common.submitting,
    keyboard: KeyboardType = KeyboardType.Text,
    above: @Composable ColumnScope.() -> Unit = {},
    below: @Composable ColumnScope.() -> Unit = {},
    options: @Composable ColumnScope.() -> Unit,
) {
    var showOptions by rememberSaveable { mutableStateOf(false) }
    val focus = remember { FocusRequester() }
    val focusOnce = LocalFocusPromptOnce.current
    LaunchedEffect(Unit) { if (focusOnce()) runCatching { focus.requestFocus() } }
    Column(Modifier.fillMaxSize().imePadding().padding(horizontal = 12.dp)) {
        com.guaardvark.mobile.ui.common.RefreshBox(common.refreshing, actions.refresh, Modifier.weight(1f)) {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
            Spacer(Modifier.size(8.dp))
            above()
            OutlinedTextField(
                common.prompt, actions.prompt,
                Modifier.fillMaxWidth().heightIn(min = 180.dp).focusRequester(focus).testTag("createPrompt"),
                placeholder = { Text(promptLabel) },
                keyboardOptions = KeyboardOptions(keyboardType = keyboard),
            )
            below()
            common.failure?.let { FailureCard(it, common.startingPlugin, actions, nav, installing = common.installingComfyui) }
            common.error?.let { e ->
                Spacer(Modifier.size(8.dp))
                if (e is GxError.Refused) RefusalNotice(e, nav.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error)
            }
            common.notice?.let { Text(it, Modifier.padding(top = 8.dp).testTag("createNotice"), style = MaterialTheme.typography.bodySmall) }
            if (common.queued) Text(stringResource(R.string.queue_saved), Modifier.padding(top = 8.dp).testTag("createQueued"), style = MaterialTheme.typography.bodySmall)
            if (common.outcomeUnknown) Text(stringResource(R.string.queue_send_unknown), Modifier.padding(top = 8.dp).testTag("createUnknown"),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            common.tracked.forEach { TrackedRow(it, actions, nav) }
        }
        }
        HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
        Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedButton(onClick = { showOptions = true }, modifier = Modifier.testTag("createOptions")) {
                Icon(Icons.Outlined.Tune, null, Modifier.size(18.dp))
                Spacer(Modifier.width(6.dp))
                Text(stringResource(R.string.create_options))
            }
            Spacer(Modifier.width(8.dp))
            Button(onClick = actions.generate, enabled = canGenerate && !busy, modifier = Modifier.weight(1f).testTag("createGenerate")) {
                if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp) else Text(generateLabel)
            }
        }
    }
    if (showOptions) {
        ModalBottomSheet(onDismissRequest = { showOptions = false }) {
            Column(
                Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().testTag("optionsSheet"),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                options()
                Spacer(Modifier.size(12.dp))
            }
        }
    }
}

/** The backend's reason and the one thing the web UI offers for it. */
/** [standing]: it says how things are, so there is nothing to dismiss until they change. */
/** [installing]: ComfyUI is being installed, with the job's own progress words; null when it is not. */
@Composable
fun FailureCard(f: CreateFailure, starting: Boolean, actions: CommonActions, nav: CreateNav, standing: Boolean = false, installing: String? = null) {
    Card(
        Modifier.fillMaxWidth().padding(top = 8.dp).testTag("createFailure"),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer),
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            f.label?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.onErrorContainer) }
            Text(f.message, color = MaterialTheme.colorScheme.onErrorContainer)
            f.action?.takeIf { it != f.message }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onErrorContainer) }
            Row {
                f.startPlugin?.let { id ->
                    TextButton(onClick = { actions.startPlugin(id) }, enabled = !starting, modifier = Modifier.testTag("startPlugin")) {
                        Text(if (starting) stringResource(R.string.create_starting) else stringResource(R.string.create_start_plugin, pluginName(id)))
                    }
                }
                if (f.installComfyui) {
                    // The machine has no ComfyUI: install it from here, then send what was refused.
                    TextButton(onClick = { actions.installComfyui(actions.generate) }, enabled = installing == null, modifier = Modifier.testTag("installComfyui")) {
                        Text(if (installing == null) stringResource(R.string.create_install_comfyui) else stringResource(R.string.create_installing_comfyui, installing).trim())
                    }
                }
                f.installAt?.let { path -> TextButton(onClick = { nav.openWeb(path) }) { Text(stringResource(R.string.create_open_manage_models)) } }
                if (!standing && installing == null) TextButton(onClick = actions.dismiss) { Text(tr("common.dismiss")) }
            }
        }
    }
}

/** The machine's image loader and client for what a create screen shows from the machine (finished renders). */
@Composable
internal fun WithMachineMedia(common: CreateCommon, vm: CreateViewModelBase, content: @Composable () -> Unit) {
    val media = rememberMachineMedia(common.machine?.id, remember(common.machine) { vm.client() })
    val context = LocalContext.current
    val host = remember(common.machine) {
        val m = common.machine
        when {
            m == null -> CreateHost()
            m.isDemo -> CreateHost(demo = true)
            else -> CreateHost(
                follow = { id -> vm.jobOf(id)?.let { LongJobService.follow(context, m, it); true } ?: false },
                finished = { id -> RatePrompt.finished(context, id) },
            )
        }
    }
    CompositionLocalProvider(LocalMachineMedia provides media, LocalCreateHost provides host, content = content)
}

/** What a job's card can do with the machine it runs on; the demo only says its results are samples. */
class CreateHost(val demo: Boolean = false, val follow: (suspend (String) -> Boolean)? = null, val finished: (String) -> Unit = {})

val LocalCreateHost = androidx.compose.runtime.staticCompositionLocalOf { CreateHost() }

/**
 * "Tell me when it's done" on a running card: asks for notifications where the phone needs it,
 * then follows the job in the background until it ends.
 */
@Composable
internal fun TellMe(t: Tracked, follow: suspend (String) -> Boolean) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var said by rememberSaveable(t.id) { mutableStateOf<Int?>(null) }
    val start: () -> Unit = {
        if (Notifier.canPost(context)) scope.launch { said = if (follow(t.id)) R.string.tell_me_on else R.string.tell_me_later }
        else said = R.string.tell_me_refused
    }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { start() }
    val answer = said
    if (answer != null) Text(stringResource(answer), Modifier.testTag("tellMeAnswer"), style = MaterialTheme.typography.bodySmall)
    // A job the machine has not listed yet can be asked about again.
    if (answer == null || answer == R.string.tell_me_later) TextButton(onClick = {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !Notifier.canPost(context)) ask.launch(Manifest.permission.POST_NOTIFICATIONS) else start()
    }, modifier = Modifier.testTag("tellMe")) { Text(stringResource(R.string.tell_me)) }
}

/**
 * What a finished job made, by the media kit's one rule: a sound plays in place; pictures and videos
 * show as stills that open full screen over this screen, so Back returns to the card with the batch
 * and the prompt still here. "N more" opens Media for a batch larger than the card shows.
 */
@Composable
private fun TrackedResult(t: Tracked, nav: CreateNav) {
    val sound = t.documentId
    val items = if (sound != null) listOf(KitItem("audio", downloadPath(sound), "", prompt = t.label))
    else t.results.mapNotNull { f ->
        val id = f.intId ?: return@mapNotNull null
        KitItem(f.media ?: "image", downloadPath(id), f.title ?: f.filename, still = thumbnailPath(f, 640), prompt = f.prompt ?: t.label)
    }
    MediaStrip(items, Modifier.testTag("trackedResults"), more = (t.resultsTotal - items.size).coerceAtLeast(0), onMore = nav.openMedia)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TrackedRow(t: Tracked, actions: CommonActions, nav: CreateNav) {
    val host = LocalCreateHost.current
    Card(Modifier.fillMaxWidth().padding(top = 8.dp).testTag("tracked-${t.id}")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(t.label, maxLines = 2, style = MaterialTheme.typography.bodyMedium)
            val status = when {
                t.status == "cancelled" -> tr("dashboard.recentRuns.status.cancelled")
                t.succeeded -> tr("video.progress.state.done")
                t.finished -> tr("dashboard.recentRuns.status.failed")
                t.status == "queued" -> tr("dashboard.recentRuns.status.queued")
                t.paused -> tr("dashboard.recentRuns.status.paused")
                else -> stringResource(R.string.create_status_running)
            }
            Text(listOfNotNull(status, t.percent?.let { "$it%" }, t.detail).joinToString(" · "), style = MaterialTheme.typography.labelMedium)
            if (!t.finished) {
                val p = t.percent
                if (p != null && p > 0) LinearProgressIndicator(progress = { p / 100f }, modifier = Modifier.fillMaxWidth())
                else LinearProgressIndicator(Modifier.fillMaxWidth())
            }
            t.failure?.let { f ->
                f.label?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.labelLarge) }
                Text(f.message, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                f.action?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            }
            if (t.succeeded) {
                if (host.demo) Text(stringResource(R.string.demo_sample_note), Modifier.testTag("demoSample"), style = MaterialTheme.typography.bodySmall)
                TrackedResult(t, nav)
                LaunchedEffect(t.id) { host.finished(t.id) }
            }
            if (!t.finished) host.follow?.let { TellMe(t, it) }
            FlowRow {
                if (!t.finished) TextButton(onClick = { actions.cancel(t.id) }) { Text(tr("common.cancel")) }
                // With the result on the card, Media is for the rest of the library; Activity is for work still going or gone wrong.
                if (t.succeeded) TextButton(onClick = nav.openMedia, modifier = Modifier.testTag("openMedia")) { Text(stringResource(R.string.create_open_media)) }
                val failed = t.finished && !t.succeeded && t.status != "cancelled"
                if (failed && t.again != null) TextButton(onClick = { actions.retry(t) }, modifier = Modifier.testTag("trackedRetry")) { Text(tr("common.retry")) }
                // Activity has the details of work still going or gone wrong; a cancelled job has nothing more to show there.
                if (!t.succeeded && t.status != "cancelled") TextButton(onClick = nav.openActivity) { Text(stringResource(R.string.create_open_activity)) }
                t.failure?.startPlugin?.let { id -> TextButton(onClick = { actions.startPlugin(id) }) { Text(stringResource(R.string.create_start_plugin, pluginName(id))) } }
                if (t.failure?.installComfyui == true && t.again != null) TextButton(onClick = { actions.installComfyui { actions.retry(t) } }, modifier = Modifier.testTag("trackedInstallComfyui")) { Text(stringResource(R.string.create_install_comfyui)) }
                if (t.finished) TextButton(onClick = { actions.dismissTracked(t.id) }) { Text(tr("common.dismiss")) }
            }
        }
    }
}

@Composable
private fun SectionLabel(text: String) = Text(text, style = MaterialTheme.typography.titleSmall)

@Composable
private fun ChoiceRow(selected: Boolean, title: String, sub: String? = null, enabled: Boolean = true, tag: String? = null, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = onClick).padding(vertical = 4.dp).let { if (tag != null) it.testTag(tag) else it },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RadioButton(selected, onClick, enabled = enabled)
        Column(Modifier.weight(1f)) {
            Text(title, color = if (enabled) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant)
            sub?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }
}

@Composable
private fun SwitchRow(label: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(checked, onChange)
    }
}

// ---------------------------------------------------------------------------
// Image

@Composable
fun ImageCreateScreen(nav: CreateNav, vm: ImageCreateViewModel = hiltViewModel()) {
    val common by vm.commonState.collectAsStateWithLifecycle()
    val state by vm.state.collectAsStateWithLifecycle()
    WithMachineMedia(common, vm) {
        ImageCreateContent(common, state, CommonActions(vm::setPrompt, { vm.generate() }, { vm.startPlugin(it) }, installComfyui = { then -> vm.installComfyui(then = then) }, vm::dismiss, { vm.cancel(it) }, vm::dismissTracked, { vm.pull() }, { t -> vm.dismissTracked(t.id); vm.setPrompt(t.again.orEmpty()); vm.generate() }),
            vm::setOptions, vm::setPerLine, nav)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ImageCreateContent(
    common: CreateCommon,
    state: ImageCreateState,
    actions: CommonActions,
    setOptions: (ImageOptions) -> Unit,
    setPerLine: (Boolean) -> Unit,
    nav: CreateNav,
) {
    val o = state.options
    val count = buildPrompts(common.prompt, state.perLine, o.lookAndFeel, o.quantity).size
    CreateLayout(
        common, actions, nav,
        promptLabel = stringResource(if (state.perLine) R.string.create_prompt_images else R.string.create_prompt_image),
        canGenerate = count > 0 && state.needsInstall == null,
        below = {
            Row(Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                FilterChip(state.perLine, { setPerLine(!state.perLine) }, label = { Text(stringResource(R.string.create_per_line)) }, modifier = Modifier.testTag("perLine"))
                Spacer(Modifier.weight(1f))
                if (count > 1) Text(stringResource(R.string.create_will_make, count), style = MaterialTheme.typography.labelMedium)
            }
            state.needsInstall?.let { m ->
                Text(stringResource(R.string.create_install_needed, m.shown), Modifier.padding(top = 6.dp), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = { nav.openWeb("/batch-images") }) { Text(stringResource(R.string.create_open_manage_models)) }
            }
            state.warnings.forEach { Text(it, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 4.dp)) }
        },
    ) {
        SectionLabel(tr("upscaling.settings.model"))
        val autoName = state.autoModel?.let { a -> state.models.firstOrNull { it.id == a }?.shown ?: a }
        ChoiceRow(o.model == "auto", tr("imagesBatch.models.autoLabel"), autoName?.let { stringResource(R.string.create_model_auto_is, it) } ?: tr("imagesBatch.models.autoDescription"), tag = "model-auto") {
            setOptions(o.copy(model = "auto"))
        }
        state.models.forEach { m ->
            val sub = if (m.isDownloaded) m.description else listOfNotNull(stringResource(R.string.create_not_installed), m.sizeGb?.let { "$it GB" }).joinToString(" · ")
            ChoiceRow(o.model == m.id, if (m.recommended) "${m.shown} ⭐" else m.shown, sub, tag = "model-${m.id}") { setOptions(o.copy(model = m.id)) }
        }
        state.unavailable.forEach { m -> ChoiceRow(false, m.shown, m.reason, enabled = false) {} }
        if (state.styles.isNotEmpty()) {
            SectionLabel(tr("audio.music.style"))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                state.styles.forEach { s ->
                    val label = tr("imagesBatch.styles.$s").takeIf { it != "imagesBatch.styles.$s" } ?: s.replaceFirstChar { it.uppercase() }
                    FilterChip(o.style == s, { setOptions(o.copy(style = s)) }, label = { Text(label) })
                }
            }
        }
        if (state.presets.isNotEmpty()) {
            SectionLabel(stringResource(R.string.create_content_type))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                FilterChip(o.contentPreset == null, { setOptions(o.copy(contentPreset = null)) }, label = { Text(stringResource(R.string.create_content_auto)) })
                state.presets.forEach { p -> FilterChip(o.contentPreset == p.name, { setOptions(o.copy(contentPreset = p.name)) }, label = { Text(p.label ?: p.name) }) }
            }
        }
        SectionLabel(stringResource(R.string.create_copies) + ": ${o.quantity}")
        Slider(o.quantity.toFloat(), { setOptions(o.copy(quantity = it.toInt().coerceIn(1, IMAGE_MAX_QUANTITY))) }, valueRange = 1f..16f, steps = 14)
        OutlinedTextField(o.lookAndFeel, { setOptions(o.copy(lookAndFeel = it)) }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.create_look)) })
        OutlinedTextField(o.negativePrompt, { setOptions(o.copy(negativePrompt = it)) }, Modifier.fillMaxWidth(), label = { Text(tr("videoGenerator.prompt.negative")) })
        OutlinedTextField(o.seed, { v -> setOptions(o.copy(seed = v.filter(Char::isDigit))) }, Modifier.fillMaxWidth(), singleLine = true,
            label = { Text(stringResource(R.string.create_seed)) }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
        SwitchRow(tr("videoGenerator.prompt.enhance"), o.autoEnhance) { setOptions(o.copy(autoEnhance = it)) }
        if (o.autoEnhance) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                FilterChip(o.enhanceAnatomy, { setOptions(o.copy(enhanceAnatomy = !o.enhanceAnatomy)) }, label = { Text(stringResource(R.string.create_enhance_anatomy)) })
                FilterChip(o.enhanceFaces, { setOptions(o.copy(enhanceFaces = !o.enhanceFaces)) }, label = { Text(stringResource(R.string.create_enhance_faces)) })
                FilterChip(o.enhanceHands, { setOptions(o.copy(enhanceHands = !o.enhanceHands)) }, label = { Text(stringResource(R.string.create_enhance_hands)) })
            }
        }
        Text(stringResource(R.string.create_defaults_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

// ---------------------------------------------------------------------------
// Video

/**
 * Camera capture into the app's cache, handed to the camera app through the FileProvider.
 *
 * The manifest declares CAMERA for the pairing scanner, and Android refuses ACTION_IMAGE_CAPTURE to an
 * app that declares it without holding it, so the permission is asked for before the camera app opens.
 */
@Composable
fun rememberPhotoInputs(onPhoto: (Uri) -> Unit): Pair<() -> Unit, () -> Unit> {
    val context = LocalContext.current
    var pending by rememberSaveable { mutableStateOf<String?>(null) }
    var refused by rememberSaveable { mutableStateOf(false) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri -> uri?.let(onPhoto) }
    val take = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        pending?.let { if (ok) onPhoto(it.toUri()) }
        pending = null
    }
    val photos = { pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }
    val openCamera = {
        val dir = File(context.cacheDir, "captures").apply { mkdirs() }
        dir.listFiles()?.filter { System.currentTimeMillis() - it.lastModified() > 24 * 60 * 60 * 1000 }?.forEach { it.delete() }
        val file = File(dir, "photo_${System.currentTimeMillis()}.jpg")
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
        pending = uri.toString()
        try {
            take.launch(uri)
        } catch (_: ActivityNotFoundException) {
            pending = null
        } catch (_: SecurityException) {
            pending = null
            refused = true
        }
    }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) openCamera() else refused = true
    }
    val camera = {
        if (granted(context, Manifest.permission.CAMERA)) openCamera() else ask.launch(Manifest.permission.CAMERA)
    }
    if (refused) {
        AlertDialog(
            onDismissRequest = { refused = false },
            text = { Text(stringResource(R.string.create_camera_refused)) },
            confirmButton = {
                TextButton(onClick = {
                    refused = false
                    context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
                }) { Text(stringResource(R.string.open_system_settings)) }
            },
            dismissButton = { TextButton(onClick = { refused = false }) { Text(tr("dialogs.shared.cancel")) } },
        )
    }
    return camera to photos
}

@Composable
fun VideoCreateScreen(nav: CreateNav, vm: VideoCreateViewModel = hiltViewModel()) {
    val common by vm.commonState.collectAsStateWithLifecycle()
    val state by vm.state.collectAsStateWithLifecycle()
    val (camera, photos) = rememberPhotoInputs { vm.addPhoto(it) }
    WithMachineMedia(common, vm) {
        VideoCreateContent(common, state, CommonActions(vm::setPrompt, { vm.generate() }, { vm.startPlugin(it) }, installComfyui = { then -> vm.installComfyui(then = then) }, vm::dismiss, { vm.cancel(it) }, vm::dismissTracked, { vm.pull() }, { t -> vm.dismissTracked(t.id); vm.setPrompt(t.again.orEmpty()); vm.generate() }),
            vm::setOptions, camera, photos, vm::removePhoto, nav)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun VideoCreateContent(
    common: CreateCommon,
    state: VideoCreateState,
    actions: CommonActions,
    setOptions: (VideoOptions) -> Unit,
    camera: () -> Unit,
    photos: () -> Unit,
    removePhoto: (StartImage) -> Unit,
    nav: CreateNav,
) {
    val o = state.options
    val ready = state.startImages.none { it.uploading } && state.notReady == null &&
        (state.imageMode || common.prompt.isNotBlank())
    CreateLayout(
        common, actions, nav,
        promptLabel = stringResource(if (state.imageMode) R.string.create_prompt_motion else R.string.create_prompt_video),
        canGenerate = ready,
        below = {
            if (state.takesImage || state.imageMode) {
                FlowRow(Modifier.fillMaxWidth().padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
                    itemVerticalAlignment = Alignment.CenterVertically) {
                    OutlinedButton(onClick = camera, modifier = Modifier.testTag("camera")) {
                        Icon(Icons.Outlined.PhotoCamera, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(stringResource(R.string.create_camera))
                    }
                    OutlinedButton(onClick = photos, modifier = Modifier.testTag("photos")) {
                        Icon(Icons.Outlined.PhotoLibrary, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(stringResource(R.string.create_photos))
                    }
                    state.startImages.forEach { i ->
                        InputChip(true, { removePhoto(i) }, label = { Text(if (i.uploading) stringResource(R.string.create_uploading) else i.name, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                            trailingIcon = { Icon(Icons.Default.Close, tr("dialogs.shared.remove"), Modifier.size(18.dp)) })
                    }
                }
            }
            state.notReady?.let { m ->
                Text(stringResource(R.string.create_install_needed, m.name), Modifier.padding(top = 6.dp), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = { nav.openWeb("/video") }) { Text(stringResource(R.string.create_open_manage_models)) }
            }
            if (state.queue.isNotEmpty()) {
                Text(stringResource(R.string.create_queue), Modifier.padding(top = 10.dp), style = MaterialTheme.typography.titleSmall)
                state.queue.forEach { q ->
                    Text("${q.position}. ${q.batchId} · ${q.stage ?: q.status}${q.percent?.let { " · ${it.toInt()}%" } ?: ""}",
                        style = MaterialTheme.typography.bodySmall, modifier = Modifier.testTag("queue-${q.batchId}"))
                }
            }
        },
    ) {
        SectionLabel(tr("upscaling.settings.model"))
        val active = (if (state.imageMode) state.activeI2v else state.activeT2v)?.let { a -> state.models.firstOrNull { it.id == a }?.name ?: a }
        ChoiceRow(o.model == null, stringResource(R.string.create_model_active), active, tag = "vmodel-active") { setOptions(o.copy(model = null)) }
        state.choices.forEach { m ->
            val sub = if (m.isReady) m.description else listOfNotNull(stringResource(R.string.create_not_installed), m.installSizeGb?.takeIf { it > 0 }?.let { "$it GB" }).joinToString(" · ")
            ChoiceRow(o.model == m.id, m.name, sub, tag = "vmodel-${m.id}") { setOptions(o.copy(model = m.id)) }
        }
        OutlinedTextField(o.lookAndFeel, { setOptions(o.copy(lookAndFeel = it)) }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.create_look)) })
        OutlinedTextField(o.negativePrompt, { setOptions(o.copy(negativePrompt = it)) }, Modifier.fillMaxWidth(), label = { Text(tr("videoGenerator.prompt.negative")) })
        OutlinedTextField(o.seed, { v -> setOptions(o.copy(seed = v.filter(Char::isDigit))) }, Modifier.fillMaxWidth(), singleLine = true,
            label = { Text(stringResource(R.string.create_seed)) }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
        SwitchRow(tr("videoGenerator.prompt.enhance"), o.enhancePrompt) { setOptions(o.copy(enhancePrompt = it)) }
        Text(stringResource(R.string.create_video_defaults_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

// ---------------------------------------------------------------------------
// Song: music, sound effects and speech

@Composable
fun SoundCreateScreen(nav: CreateNav, vm: SoundCreateViewModel = hiltViewModel()) {
    val common by vm.commonState.collectAsStateWithLifecycle()
    val state by vm.state.collectAsStateWithLifecycle()
    WithMachineMedia(common, vm) {
        SoundCreateContent(common, state, CommonActions(vm::setPrompt, { vm.generate() }, { vm.startPlugin(it) }, installComfyui = { then -> vm.installComfyui(then = then) }, vm::dismiss, { vm.cancel(it) }, vm::dismissTracked, { vm.pull() }, { t -> vm.dismissTracked(t.id); vm.setPrompt(t.again.orEmpty()); vm.generate() }),
            SoundActions(vm::setKind, vm::setOptions, { vm.arrange() }, vm::editArrangement), nav)
    }
}

data class SoundActions(
    val kind: (SoundKind) -> Unit = {},
    val options: (SoundOptions) -> Unit = {},
    val arrange: () -> Unit = {},
    val editArrangement: (com.guaardvark.mobile.net.ArrangementDto?) -> Unit = {},
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SoundCreateContent(common: CreateCommon, state: SoundCreateState, actions: CommonActions, sound: SoundActions, nav: CreateNav) {
    val o = state.options
    val needsArrangement = state.ace15 && state.arrangement == null
    CreateLayout(
        common,
        if (needsArrangement) actions.copy(generate = sound.arrange) else actions,
        nav,
        promptLabel = stringResource(when (state.kind) { SoundKind.MUSIC -> R.string.create_prompt_music; SoundKind.FX -> R.string.create_prompt_fx; SoundKind.SPEECH -> R.string.create_prompt_speech }),
        canGenerate = common.prompt.isNotBlank() && state.missing == null,
        generateLabel = stringResource(if (needsArrangement) R.string.create_arrange else R.string.create_generate),
        busy = common.submitting || state.arranging,
        above = {
            Row(Modifier.fillMaxWidth().padding(bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                SoundKind.entries.forEach { k ->
                    FilterChip(state.kind == k, { sound.kind(k) }, modifier = Modifier.testTag("sound-${k.name}"), label = {
                        Text(stringResource(when (k) { SoundKind.MUSIC -> R.string.create_sound_music; SoundKind.FX -> R.string.create_sound_fx; SoundKind.SPEECH -> R.string.create_sound_speech }))
                    })
                }
            }
        },
        below = {
            if (state.kind == SoundKind.MUSIC && !o.instrumental && !state.ace15) {
                OutlinedTextField(o.lyrics, { sound.options(o.copy(lyrics = it)) }, Modifier.fillMaxWidth().padding(top = 6.dp).heightIn(min = 100.dp).testTag("lyrics"),
                    label = { Text(tr("audio.music.lyrics")) }, supportingText = { Text(tr("audio.music.lyricsEmptyInstrumental")) })
            }
            if (state.needsService && !state.plugin.running && state.models.isNotEmpty() && common.failure == null) {
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 6.dp)) {
                    Text(stringResource(R.string.create_service_stopped), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                    TextButton(onClick = { actions.startPlugin("audio_foundry") }, enabled = !common.startingPlugin, modifier = Modifier.testTag("startAudio")) {
                        Text(if (common.startingPlugin) stringResource(R.string.create_starting) else stringResource(R.string.create_start_plugin, "Audio Foundry"))
                    }
                }
            }
            state.missing?.let { m ->
                Text(stringResource(R.string.create_install_needed, m.name), Modifier.padding(top = 6.dp), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = { nav.openWeb("/audio") }) { Text(stringResource(R.string.create_open_manage_models)) }
            }
            state.arrangement?.let { a -> ArrangementCard(a, o.instrumental, sound.editArrangement) }
        },
    ) {
        when (state.kind) {
            SoundKind.MUSIC -> {
                SectionLabel(tr("upscaling.settings.model"))
                state.musicModels.forEach { m ->
                    ChoiceRow(o.musicModel == m.id, m.name, if (m.installed) m.description else stringResource(R.string.create_not_installed), tag = "smodel-${m.id}") {
                        sound.options(o.copy(musicModel = m.id))
                    }
                }
                SwitchRow(tr("audio.music.instrumentalOnly"), o.instrumental) { sound.options(o.copy(instrumental = it)) }
                SectionLabel(stringResource(R.string.create_duration, o.musicSeconds))
                val r = SoundOptions.MUSIC_SECONDS
                Slider(o.musicSeconds.toFloat(), { sound.options(o.copy(musicSeconds = (it / SoundOptions.MUSIC_STEP).toInt() * SoundOptions.MUSIC_STEP)) },
                    valueRange = r.first.toFloat()..r.last.toFloat(), steps = (r.last - r.first) / SoundOptions.MUSIC_STEP - 1)
                if (songFormatOffered(o.musicModel)) {
                    SectionLabel(tr("audio.music.fileFormat"))
                    ChoiceRow(o.musicFormat != "mp3", "WAV", tr("audio.music.formatWavHelp"), tag = "sformat-wav") { sound.options(o.copy(musicFormat = "wav")) }
                    ChoiceRow(o.musicFormat == "mp3", "MP3", tr("audio.music.formatMp3Help"), tag = "sformat-mp3") { sound.options(o.copy(musicFormat = "mp3")) }
                }
            }
            SoundKind.FX -> {
                SectionLabel(stringResource(R.string.create_duration, o.fxSeconds))
                val r = SoundOptions.FX_SECONDS
                Slider(o.fxSeconds.toFloat(), { sound.options(o.copy(fxSeconds = it.toInt())) }, valueRange = r.first.toFloat()..r.last.toFloat())
            }
            SoundKind.SPEECH -> {
                SectionLabel(tr("audio.page.voiceTab"))
                ChoiceRow(o.voiceId == SoundOptions.DEFAULT_VOICE, stringResource(R.string.create_voice_default), tr("audio.voice.automatic")) {
                    sound.options(o.copy(voiceId = SoundOptions.DEFAULT_VOICE))
                }
                state.voices.forEach { (id, label) -> ChoiceRow(o.voiceId == id, label) { sound.options(o.copy(voiceId = id)) } }
                TextButton(onClick = { nav.openWeb("/audio") }) { Text(stringResource(R.string.create_clone_voice)) }
            }
        }
    }
}

@Composable
private fun ArrangementCard(a: com.guaardvark.mobile.net.ArrangementDto, instrumental: Boolean, edit: (com.guaardvark.mobile.net.ArrangementDto?) -> Unit) {
    Card(Modifier.fillMaxWidth().padding(top = 8.dp).testTag("arrangement")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(R.string.create_arrangement), style = MaterialTheme.typography.labelLarge)
            OutlinedTextField(a.caption, { edit(a.copy(caption = it)) }, Modifier.fillMaxWidth(), label = { Text(tr("audio.music.caption")) })
            if (!instrumental) {
                OutlinedTextField(a.lyrics.orEmpty(), { edit(a.copy(lyrics = it)) }, Modifier.fillMaxWidth().heightIn(min = 100.dp), label = { Text(tr("audio.music.lyrics")) })
            }
            Text(listOfNotNull(a.bpmInt?.let { "$it bpm" }, a.keyscale, a.meter?.let { METERS[it] ?: it }).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall)
            TextButton(onClick = { edit(null) }) { Text(tr("common.dismiss")) }
        }
    }
}

/** AudioFoundryPage METERS: the planner's beats-per-bar value as the page shows it. */
private val METERS = mapOf("4" to "4/4", "3" to "3/4", "6" to "6/8", "2" to "2/4")
