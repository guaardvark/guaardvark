package com.guaardvark.mobile.ui.approvals

import android.content.Context
import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.R
import com.guaardvark.mobile.approval.approvalStatement
import com.guaardvark.mobile.approval.shortened
import com.guaardvark.mobile.approval.visibleText
import com.guaardvark.mobile.data.Biometrics
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.VoiceApprovalDto
import com.guaardvark.mobile.ui.common.errorText
import kotlinx.coroutines.delay

/** What the voice team's section can ask for. */
data class VoiceTeamActions(
    val approve: (VoiceApprovalDto) -> Unit = {},
    val decline: (VoiceApprovalDto) -> Unit = {},
    val enroll: (String) -> Unit = {},
    val setUpBiometrics: () -> Unit = {},
    val clearNote: () -> Unit = {},
    val pair: () -> Unit = {},
)

/** Where McBeak keeps the keys that may approve, at the machine. */
private const val KEY_LIST_FILE = "~/.config/mcbeak/approvers.json"

/** What McBeak's voice team wants to do, each action whole, and this phone's part in approving it. Stateless. */
@Composable
fun VoiceTeamSection(state: VoiceTeamState, actions: VoiceTeamActions, now: () -> Long = System::currentTimeMillis) {
    val machine = state.machine?.name.orEmpty()
    if (state.needsPairing) return PairingCard(machine, actions.pair)
    Column(Modifier.testTag("voiceTeam"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        val stopped = state.approvals?.data?.running == false
        // What the page itself says below for as long as it is so is not said twice.
        val saidBelow = (state.note == VoiceNote.NOT_RUNNING && stopped) || (state.note == VoiceNote.ADDED_WAITING && state.role == PhoneRole.NO_KEY_LEFT)
        state.note?.takeUnless { saidBelow }?.let { NoteRow(state, it, machine, actions.clearNote) }
        state.readError?.let { Text(errorText(it), color = MaterialTheme.colorScheme.error) }
        if (stopped) {
            Text(stringResource(R.string.voice_not_running, machine), Modifier.testTag("voiceNotRunning"))
        } else if (state.pending.isEmpty()) {
            Text(stringResource(R.string.voice_empty), style = MaterialTheme.typography.bodyMedium)
        }
        state.pending.forEach { a -> key(a.id) { ApprovalCard(a, state, actions, now) } }
        PhoneCard(state, machine, actions)
    }
}

/** What a phone that was added by its machine's address sees: McBeak answers paired phones only. */
@Composable
private fun PairingCard(machine: String, onPair: () -> Unit) = Card(Modifier.fillMaxWidth().testTag("voiceNeedsPairing")) {
    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.voice_needs_pairing, machine), style = MaterialTheme.typography.bodyMedium)
        Button(onClick = onPair) { Text(stringResource(R.string.pair_scan)) }
    }
}

@Composable
private fun NoteRow(state: VoiceTeamState, note: VoiceNote, machine: String, onDismiss: () -> Unit) {
    val text = when (note) {
        VoiceNote.APPROVED -> stringResource(R.string.approval_answered_approved)
        VoiceNote.DECLINED -> stringResource(R.string.voice_declined)
        VoiceNote.ADDED -> stringResource(R.string.voice_added)
        VoiceNote.ADDED_WAITING -> stringResource(R.string.voice_added_waiting)
        VoiceNote.GONE -> stringResource(R.string.voice_gone)
        VoiceNote.NOT_RUNNING -> stringResource(R.string.voice_not_running, machine)
        VoiceNote.SIGNATURE_REFUSED -> stringResource(R.string.voice_signature_refused, machine) + machineSaid(state)
        VoiceNote.CODE_REFUSED -> stringResource(R.string.voice_code_refused, machine) + machineSaid(state)
        VoiceNote.KEY_ENDED -> stringResource(R.string.voice_key_ended, machine)
        VoiceNote.KEY_FAILED -> stringResource(R.string.voice_key_failed)
        VoiceNote.NOT_CONFIRMED -> stringResource(R.string.strong_auth_failed)
        VoiceNote.PROMPT_ERROR -> state.noteText.orEmpty() + " " + stringResource(R.string.strong_auth_failed)
        VoiceNote.ERROR -> state.noteError?.let { errorText(it) }.orEmpty()
    }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(text, color = if (note.isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary,
            modifier = Modifier.weight(1f).testTag("voiceNote"))
        TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
    }
}

/** The machine's own words, on a line of their own: they tell a wrong code from a key it cannot use. */
@Composable
private fun machineSaid(state: VoiceTeamState): String = state.noteError?.let { "\n" + errorText(it) }.orEmpty()

@Composable
private fun ApprovalCard(a: VoiceApprovalDto, state: VoiceTeamState, actions: VoiceTeamActions, now: () -> Long) {
    val member = visibleText(a.member.orEmpty())
    val text = a.text.orEmpty()
    val shown = remember(text) { visibleText(text) }
    val start = remember(shown) { shortened(shown) }
    var whole by rememberSaveable(a.id) { mutableStateOf(false) }
    val complete = remember(a) { approvalStatement(a) != null }
    var clock by remember { mutableLongStateOf(now()) }
    LaunchedEffect(Unit) { while (true) { delay(1000); clock = now() } }
    val left = state.approvals?.timeLeftMs(a, clock)
    // The machine decides what has lapsed; the phone only says so itself when it knows the machine's clock.
    val lapsed = left != null && left <= 0 && state.approvals.clockAheadMs != null
    val busy = state.busy != null
    Card(Modifier.fillMaxWidth().testTag("voice-${a.id}")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(
                when (a.action) {
                    "run" -> stringResource(R.string.voice_wants_run, member)
                    "write" -> stringResource(R.string.voice_wants_write, member)
                    "add-approver" -> stringResource(R.string.voice_wants_add_approver)
                    else -> stringResource(R.string.voice_wants_other, member, visibleText(a.action.orEmpty()))
                },
                style = MaterialTheme.typography.titleSmall,
            )
            a.folder?.takeIf { it.isNotEmpty() }?.let {
                Text(stringResource(R.string.voice_folder, visibleText(it)), style = MaterialTheme.typography.bodySmall)
            }
            Surface(color = MaterialTheme.colorScheme.surfaceContainerHighest, shape = MaterialTheme.shapes.small, modifier = Modifier.fillMaxWidth()) {
                SelectionContainer {
                    Text(
                        if (whole || start == null) shown else start,
                        Modifier.padding(10.dp).testTag("voiceText-${a.id}"),
                        fontFamily = FontFamily.Monospace,
                        style = MaterialTheme.typography.bodyMedium.copy(textDirection = TextDirection.Ltr),
                    )
                }
            }
            if (shown != text) Text(stringResource(R.string.voice_hidden_characters), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            if (start != null && !whole) {
                Text(stringResource(R.string.voice_cut, start.length, shown.length), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                PlainButton({ whole = true }) { Text(stringResource(R.string.voice_show_all)) }
            }
            when {
                lapsed -> Text(stringResource(R.string.voice_lapsed), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                left != null -> Text(stringResource(R.string.voice_time_left, minutes(left)), Modifier.testTag("voiceTimeLeft-${a.id}"), style = MaterialTheme.typography.bodySmall)
            }
            if (!complete) Text(stringResource(R.string.voice_incomplete), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (state.role == PhoneRole.APPROVER && state.biometrics == Biometrics.READY) {
                    Button(onClick = { actions.approve(a) }, enabled = !busy && !lapsed && complete && (whole || start == null)) {
                        Text(if (state.busy == a.id) tr("approvals.working") else stringResource(R.string.voice_approve))
                    }
                }
                PlainButton({ actions.decline(a) }, enabled = !busy && !lapsed && !a.id.isNullOrEmpty()) { Text(stringResource(R.string.voice_decline)) }
            }
        }
    }
}

/** Outlined, in the text's own color: on a card the default outline and label are so faint that the button looks switched off. */
@Composable
private fun PlainButton(onClick: () -> Unit, enabled: Boolean = true, label: @Composable () -> Unit) = OutlinedButton(
    onClick, enabled = enabled,
    colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.onSurface),
    border = BorderStroke(1.dp, if (enabled) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.outlineVariant),
) { label() }

/** "4:09" */
private fun minutes(ms: Long): String = (ms.coerceAtLeast(0) / 1000).let { "%d:%02d".format(it / 60, it % 60) }

/** Whether this phone can approve, and the way to make it one that can. */
@Composable
private fun PhoneCard(state: VoiceTeamState, machine: String, actions: VoiceTeamActions) {
    var adding by rememberSaveable { mutableStateOf(false) }
    val enrolling = state.busy == VoiceTeamState.ENROLLING
    Card(Modifier.fillMaxWidth().testTag("voicePhone")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(
                when (state.role) {
                    PhoneRole.APPROVER -> stringResource(R.string.voice_phone_ready, machine)
                    PhoneRole.NONE -> stringResource(R.string.voice_phone_none, machine)
                    PhoneRole.NOT_LISTED -> stringResource(R.string.voice_phone_not_listed, machine)
                    PhoneRole.KEY_ENDED -> stringResource(R.string.voice_key_ended, machine)
                    PhoneRole.NO_KEY_LEFT -> stringResource(R.string.voice_no_key_left, machine, KEY_LIST_FILE)
                },
                style = MaterialTheme.typography.bodyMedium,
            )
            when (state.biometrics) {
                Biometrics.NO_SENSOR -> Text(stringResource(R.string.voice_no_sensor), color = MaterialTheme.colorScheme.error)
                Biometrics.NONE_SET_UP -> {
                    Text(stringResource(R.string.voice_no_fingerprint), color = MaterialTheme.colorScheme.error)
                    Button(onClick = actions.setUpBiometrics) { Text(stringResource(R.string.voice_set_up_fingerprint)) }
                }
                Biometrics.READY -> if (state.role != PhoneRole.APPROVER) {
                    Button(onClick = { adding = true }, enabled = state.busy == null && state.approvals?.data?.running == true) {
                        Text(if (enrolling) tr("approvals.working") else stringResource(R.string.voice_use_phone))
                    }
                }
            }
        }
    }
    if (adding) CodeDialog(machine, onDismiss = { adding = false }) { adding = false; actions.enroll(it) }
}

@Composable
private fun CodeDialog(machine: String, onDismiss: () -> Unit, onCode: (String) -> Unit) {
    var code by rememberSaveable { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.voice_use_phone)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.voice_code_body, machine))
                OutlinedTextField(
                    code, { v -> code = v.filter { it in '0'..'9' }.take(CODE_DIGITS) },
                    label = { Text(stringResource(R.string.voice_code_label)) }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                    modifier = Modifier.testTag("voiceCode"),
                )
            }
        },
        confirmButton = { TextButton(onClick = { onCode(code) }, enabled = code.length == CODE_DIGITS) { Text(stringResource(R.string.voice_code_add)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

private const val CODE_DIGITS = 6

/** The phone's own page for adding a fingerprint or face; its security settings where there is no such page. */
fun openBiometricSetup(context: Context) {
    val enroll = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
        Intent(Settings.ACTION_BIOMETRIC_ENROLL).putExtra(Settings.EXTRA_BIOMETRIC_AUTHENTICATORS_ALLOWED, BIOMETRIC_STRONG)
    } else null
    if (enroll != null && runCatching { context.startActivity(enroll) }.isSuccess) return
    runCatching { context.startActivity(Intent(Settings.ACTION_SECURITY_SETTINGS)) }
}
