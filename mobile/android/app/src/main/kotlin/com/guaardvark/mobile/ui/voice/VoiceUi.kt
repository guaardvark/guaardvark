package com.guaardvark.mobile.ui.voice

import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.stateDescription
import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.VolumeOff
import androidx.compose.material3.AlertDialog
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
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.SpeechModelBody
import com.guaardvark.mobile.net.SpeechModelDto
import com.guaardvark.mobile.net.VoiceStatusDto
import com.guaardvark.mobile.net.VoicesDto
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.voice.ActivationMode
import com.guaardvark.mobile.voice.VoiceNotice
import com.guaardvark.mobile.voice.VoicePhase
import com.guaardvark.mobile.voice.VoiceSettings
import com.guaardvark.mobile.voice.VoiceState
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

/** What a mic button can do; the chat's view model provides it. */
data class VoiceActions(
    val pressStart: () -> Unit = {},
    val holdConfirmed: () -> Unit = {},
    val pressEnd: () -> Unit = {},
    val stop: () -> Unit = {},
    val stopSpeaking: () -> Unit = {},
    val clearNotice: () -> Unit = {},
    val settings: ((VoiceSettings) -> VoiceSettings) -> Unit = {},
)

/** How long a press must last to be a hold (push to talk) rather than a tap. */
private const val HOLD_AFTER_MS = 300L

/**
 * The microphone permission, asked at first use with one plain reason. A refusal the system
 * will not ask about again offers the app's page in system settings.
 */
class MicGate(val granted: () -> Boolean, val ask: () -> Unit)

@Composable
fun rememberMicGate(): MicGate {
    val context = LocalContext.current
    var rationale by remember { mutableStateOf(false) }
    var blocked by remember { mutableStateOf(false) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (!ok) blocked = true
    }
    if (rationale) {
        AlertDialog(
            onDismissRequest = { rationale = false },
            text = { Text(stringResource(R.string.voice_mic_rationale)) },
            confirmButton = {
                TextButton(onClick = { rationale = false; launcher.launch(Manifest.permission.RECORD_AUDIO) }) { Text(stringResource(R.string.voice_mic_allow)) }
            },
            dismissButton = { TextButton(onClick = { rationale = false }) { Text(tr("common.cancel")) } },
        )
    }
    if (blocked) {
        AlertDialog(
            onDismissRequest = { blocked = false },
            text = { Text(stringResource(R.string.voice_mic_denied)) },
            confirmButton = {
                TextButton(onClick = {
                    blocked = false
                    context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
                }) { Text(stringResource(R.string.voice_mic_open_settings)) }
            },
            dismissButton = { TextButton(onClick = { blocked = false }) { Text(tr("common.cancel")) } },
        )
    }
    return remember(context) {
        MicGate(
            granted = { ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED },
            ask = { rationale = true },
        )
    }
}

/**
 * A mic button. Holding it talks (push to talk) whatever the mode; a tap does what the
 * activation mode says (tap to talk, hands-free on and off, or a hint in push-to-talk mode),
 * and stops a reply being spoken.
 */
@Composable
fun MicButton(state: VoiceState, actions: VoiceActions, gate: MicGate, modifier: Modifier = Modifier, size: Dp = 48.dp) {
    val label = tr("voice.page.microphone")
    val phase = phaseText(state.phase)
    val on = state.mic != null
    val current by rememberUpdatedState(actions)
    val colors = MaterialTheme.colorScheme
    Box(
        modifier
            .size(size)
            .clip(CircleShape)
            .background(if (on) colors.primary else colors.surfaceVariant)
            .border(0.5.dp, colors.outlineVariant, CircleShape)
            .semantics {
                contentDescription = label
                role = androidx.compose.ui.semantics.Role.Button
                stateDescription = phase
                // TalkBack's double tap is a tap: what the activation mode says, as a finger's tap does.
                onClick(label) {
                    if (!gate.granted()) gate.ask() else { current.pressStart(); current.pressEnd() }
                    true
                }
            }
            .testTag("mic")
            .pointerInput(Unit) {
                awaitEachGesture {
                    awaitFirstDown()
                    if (!gate.granted()) {
                        waitForUpOrCancellation()
                        gate.ask()
                        return@awaitEachGesture
                    }
                    current.pressStart()
                    val up = withTimeoutOrNull(HOLD_AFTER_MS) { waitForUpOrCancellation() }
                    if (up == null) {
                        current.holdConfirmed()
                        waitForUpOrCancellation()
                    }
                    current.pressEnd()
                }
            },
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            if (state.micProblem != null) Icons.Default.MicOff else Icons.Default.Mic, null,
            tint = if (on) colors.onPrimary else colors.onSurfaceVariant,
            modifier = Modifier.size(size / 2),
        )
    }
}

/** The web UI's phase words (messages.voicePhase). */
@Composable
fun phaseText(phase: VoicePhase): String = when (phase) {
    VoicePhase.OFF -> tr("messages.voicePhase.micOff")
    VoicePhase.LISTENING -> tr("messages.voicePhase.listening.title")
    VoicePhase.HEARING -> tr("messages.voicePhase.hearing.title")
    VoicePhase.TRANSCRIBING -> tr("messages.voicePhase.transcribing")
    VoicePhase.WAITING -> tr("messages.voicePhase.responding.title")
    VoicePhase.SPEAKING -> tr("messages.voicePhase.speaking.title")
}

@Composable
fun noticeText(n: VoiceNotice): String = when {
    n.webKey != null -> tr(n.webKey, *n.args.map { it.key to it.value }.toTypedArray())
    n.res != null -> stringResource(n.res)
    else -> n.text.orEmpty()
}

/** The voice line above the composer while the mic is on or a notice is waiting. */
@Composable
fun VoiceStrip(state: VoiceState, actions: VoiceActions, showPhase: Boolean = true) {
    if (state.phase == VoicePhase.OFF && state.notice == null) return
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp).testTag("voiceStrip")) {
        if (state.phase != VoicePhase.OFF) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(if (showPhase) phaseText(state.phase) else "", style = MaterialTheme.typography.labelMedium, modifier = Modifier.weight(1f))
                if (state.phase == VoicePhase.SPEAKING) {
                    IconButton(onClick = actions.stopSpeaking) { Icon(Icons.Default.VolumeOff, tr("voice.session.stopSpeaking")) }
                }
                if (state.mic != null) TextButton(onClick = actions.stop) { Text(tr("voice.session.stopListening")) }
            }
            if (state.mic != null) LinearProgressIndicator(progress = { (state.level * 5f).coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth().height(2.dp))
        }
        state.notice?.let { n ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(noticeText(n), style = MaterialTheme.typography.bodySmall,
                    color = if (n.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.weight(1f).testTag("voiceNotice"))
                TextButton(onClick = actions.clearNotice) { Text(tr("common.dismiss")) }
            }
        }
    }
}

/** What the machine says about voice (VoiceChatPage "This machine"), its voices and speech models. */
data class VoiceMachineState(
    val status: VoiceStatusDto? = null,
    val voices: VoicesDto? = null,
    val speechModel: SpeechModelDto? = null,
    val error: GxError? = null,
    val loading: Boolean = false,
)

@HiltViewModel
class VoiceToolViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(VoiceMachineState())
    val state: StateFlow<VoiceMachineState> = _state.asStateFlow()

    init { refresh() }

    private suspend fun client() = combine(store.machines, store.selectedId) { l, sel -> l.firstOrNull { it.id == sel } ?: l.firstOrNull() }
        .first()?.let { connections.client(it) }

    fun refresh() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(loading = true, error = null) }
        try {
            val status = c.on(c.voice, "/api/voice/status") { status() }
            val voices = runCatching { c.on(c.voice, "/api/voice/voices") { voices() } }.getOrNull()
            val model = runCatching { c.on(c.voice, "/api/voice/speech-model") { speechModel() }.data }.getOrNull()
            _state.update { it.copy(status = status, voices = voices, speechModel = model, loading = false) }
        } catch (e: GxError) {
            _state.update { it.copy(error = e, loading = false) }
        }
    }

    fun setSpeechModel(id: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val m = c.on(c.voice, "/api/voice/speech-model") { setSpeechModel(SpeechModelBody(id)) }.data
            _state.update { it.copy(speechModel = m ?: it.speechModel) }
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
        }
    }
}

/**
 * Chat's Voice tool (VoiceChatPage): a large mic, the listening mode, what was heard, and
 * the settings the web UI offers. The conversation below it is the chat itself.
 */
@Composable
fun VoicePanel(state: VoiceState, settings: VoiceSettings, actions: VoiceActions, gate: MicGate, onSettings: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(12.dp).testTag("voicePanel"), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            // The modes scroll when they do not fit (large text, long translations), so the settings button keeps its size.
            Row(Modifier.weight(1f, fill = false).horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
                ActivationMode.entries.forEach { m ->
                    FilterChip(
                        selected = settings.mode == m,
                        onClick = { actions.settings { it.copy(activation = m.id) } },
                        label = { Text(tr("options.voiceActivation.${m.id}.label"), maxLines = 1) },
                        modifier = Modifier.padding(end = 6.dp).testTag("mode-${m.id}"),
                    )
                }
            }
            IconButton(onClick = onSettings, modifier = Modifier.testTag("voiceSettings")) { Icon(Icons.Default.Settings, tr("voice.session.voiceSettings")) }
        }
        MicButton(state, actions, gate, size = 88.dp)
        Text(
            if (state.phase == VoicePhase.OFF) stringResource(
                when (settings.mode.id) {
                    "push" -> R.string.voice_help_push
                    "toggle" -> R.string.voice_help_toggle
                    else -> R.string.voice_help_handsfree
                },
            ) else phaseText(state.phase),
            style = MaterialTheme.typography.bodySmall,
        )
        state.heard.lastOrNull()?.let { Text(tr("voice.session.heardText", "text" to it), style = MaterialTheme.typography.bodyMedium) }
    }
    HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
}

/** The Voice tool in the demo: why there is no mic here. */
@Composable
fun VoiceNeedsMachine() {
    Column(Modifier.fillMaxWidth().padding(24.dp).testTag("voiceNeedsMachine"), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Icon(Icons.Default.MicOff, null, Modifier.size(44.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(stringResource(R.string.demo_voice_title), style = MaterialTheme.typography.titleMedium)
        Text(stringResource(R.string.demo_voice_body), style = MaterialTheme.typography.bodyMedium, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
    }
    HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
}

/** Voice settings: the phone's listening settings and the machine's voices and speech model. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun VoiceSettingsSheet(state: VoiceState, settings: VoiceSettings, actions: VoiceActions, onClose: () -> Unit, vm: VoiceToolViewModel = hiltViewModel()) {
    val machine by vm.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.refresh() }
    ModalBottomSheet(onDismissRequest = onClose) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(tr("voice.page.thisMachine"), style = MaterialTheme.typography.titleMedium)
            machine.error?.let { Text(errorText(it), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            val st = machine.status
            StatusRow(tr("voice.page.speechRecognition"), when {
                st == null -> stringResource(R.string.voice_status_unknown)
                st.speechModelInstalled -> tr("voice.page.ready") + " · " + tr("voice.page.whisperOnMachine", "model" to (st.speechModelId ?: ""))
                else -> tr("voice.page.modelNotInstalled") + " · " + tr("voice.page.installSpeechModel")
            })
            val installedVoices = machine.voices?.voices?.filter { it.available }.orEmpty()
            StatusRow(tr("voice.page.spokenReplies"), when {
                machine.voices == null -> stringResource(R.string.voice_status_unknown)
                installedVoices.isNotEmpty() -> tr("voice.page.voicesInstalled", "count" to installedVoices.size)
                else -> tr("voice.page.noVoiceInstalled")
            })
            HorizontalDivider()
            SwitchRow(tr("voice.session.speakReplies"), settings.ttsEnabled) { on -> actions.settings { it.copy(ttsEnabled = on) } }
            if (installedVoices.isNotEmpty()) {
                val engine = machine.voices?.engine.orEmpty()
                Picker(
                    label = if (engine.isNotEmpty()) tr("voice.session.replyVoiceEngine", "engine" to engine) else tr("voice.session.replyVoice"),
                    current = installedVoices.firstOrNull { it.id == settings.voice }?.let { it.name ?: it.id } ?: stringResource(R.string.voice_default_voice),
                    options = listOf(null to stringResource(R.string.voice_default_voice)) + installedVoices.map { it.id to (it.name ?: it.id) },
                ) { id -> actions.settings { it.copy(voice = id) } }
            }
            machine.speechModel?.takeIf { it.installed.isNotEmpty() }?.let { m ->
                Picker(
                    label = tr("voice.speechModel.label"),
                    current = m.modelName ?: m.model.orEmpty(),
                    options = m.installed.map { it.id to (it.name ?: it.id) },
                ) { id -> id?.let(vm::setSpeechModel) }
            }
            HorizontalDivider()
            Text(tr("voice.page.howMicListens"), style = MaterialTheme.typography.titleMedium)
            Text(stringResource(R.string.voice_silence_threshold), style = MaterialTheme.typography.bodyMedium)
            LinearProgressIndicator(progress = { (state.level / VoiceSettings.THRESHOLD_MAX.toFloat()).coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth().height(4.dp))
            Slider(
                value = settings.silenceThreshold.toFloat(),
                onValueChange = { v -> actions.settings { it.copy(silenceThreshold = Math.round(v * 100) / 100.0) } },
                valueRange = VoiceSettings.THRESHOLD_MIN.toFloat()..VoiceSettings.THRESHOLD_MAX.toFloat(),
                modifier = Modifier.testTag("threshold"),
            )
            Text(stringResource(R.string.voice_silence_threshold_help), style = MaterialTheme.typography.bodySmall)
            Text(stringResource(R.string.voice_silence_timeout, settings.silenceTimeout / 1000.0), style = MaterialTheme.typography.bodyMedium)
            Slider(
                value = settings.silenceTimeout.toFloat(),
                onValueChange = { v -> actions.settings { it.copy(silenceTimeout = (Math.round(v / 500f) * 500L)) } },
                valueRange = VoiceSettings.SILENCE.min.toFloat()..VoiceSettings.SILENCE.max.toFloat(),
            )
            Text(stringResource(R.string.voice_max_segment, (settings.maxSegmentDuration / 1000).toInt()), style = MaterialTheme.typography.bodyMedium)
            Slider(
                value = settings.maxSegmentDuration.toFloat(),
                onValueChange = { v -> actions.settings { it.copy(maxSegmentDuration = (Math.round(v / 5000f) * 5000L)) } },
                valueRange = VoiceSettings.MAX_SEGMENT.min.toFloat()..VoiceSettings.MAX_SEGMENT.max.toFloat(),
            )
            SwitchRow(stringResource(R.string.voice_barge_in), settings.bargeIn, stringResource(R.string.voice_barge_in_help)) { on -> actions.settings { it.copy(bargeIn = on) } }
            SwitchRow(stringResource(R.string.voice_keep_listening), settings.keepListening, stringResource(R.string.voice_keep_listening_help)) { on -> actions.settings { it.copy(keepListening = on) } }
        }
    }
}

@Composable
private fun StatusRow(label: String, value: String) {
    Row(Modifier.fillMaxWidth()) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        Text(value, Modifier.weight(1.4f), style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun SwitchRow(label: String, value: Boolean, help: String? = null, onChange: (Boolean) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(label, style = MaterialTheme.typography.bodyMedium)
            help?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
        }
        Switch(value, onChange)
    }
}

@Composable
private fun Picker(label: String, current: String, options: List<Pair<String?, String>>, onPick: (String?) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        Column(Modifier.fillMaxWidth().clickable { open = true }.padding(vertical = 6.dp)) {
            Text(label, style = MaterialTheme.typography.bodyMedium)
            Text(current, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
        }
        DropdownMenu(open, { open = false }) {
            options.forEach { (id, name) -> DropdownMenuItem(text = { Text(name) }, onClick = { open = false; onPick(id) }) }
        }
    }
}
