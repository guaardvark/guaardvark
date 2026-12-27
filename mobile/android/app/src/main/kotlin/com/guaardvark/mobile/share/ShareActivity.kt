package com.guaardvark.mobile.share

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.guaardvark.mobile.MainActivity
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.i18n.I18n
import com.guaardvark.mobile.i18n.LocalI18n
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.notify.Notifier
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.library.formatSize
import com.guaardvark.mobile.ui.theme.GxTheme
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import javax.inject.Inject

/**
 * The target of Android's share sheet (ACTION_SEND, ACTION_SEND_MULTIPLE) for
 * text, links, pictures, video, audio and other files. Its own entry point, so
 * it works when the app was not running.
 */
@AndroidEntryPoint
class ShareActivity : AppCompatActivity() {
    @Inject lateinit var i18n: I18n
    @Inject lateinit var store: MachineStore
    @Inject lateinit var appLock: com.guaardvark.mobile.lock.AppLock
    private val vm: ShareViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val content = SharedContent.from(intent)
        vm.receive(content)
        setContent {
            var settings by remember { mutableStateOf(AppSettings()) }
            androidx.compose.runtime.LaunchedEffect(Unit) { settings = store.settings.first() }
            CompositionLocalProvider(LocalI18n provides i18n) {
                GxTheme(settings) {
                    val lock by appLock.state.collectAsStateWithLifecycle()
                    val open = lock == com.guaardvark.mobile.lock.LockState.OPEN
                    // Behind the app lock like MainActivity: the machine list and what was shared stay
                    // hidden, from sight and accessibility services, until the person unlocks.
                    if (!open) {
                        com.guaardvark.mobile.lock.LockScreen(checking = lock == com.guaardvark.mobile.lock.LockState.CHECKING, onUnlocked = appLock::unlocked)
                        return@GxTheme
                    }
                    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                        val state by vm.state.collectAsStateWithLifecycle()
                        val scope = rememberCoroutineScope()
                        var sending by remember { mutableStateOf(false) }
                        fun send() {
                            scope.launch { vm.send()?.let(::finishWith) ?: run { sending = false } }
                        }
                        // The upload reports in a notification; it goes ahead whatever the answer is.
                        val askNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { send() }
                        ShareContent(
                            state, sending,
                            onMachine = vm::pickMachine,
                            onDestination = vm::pickDestination,
                            onSend = {
                                sending = true
                                if (needsNotificationAnswer(this@ShareActivity, state.destination)) askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
                                else send()
                            },
                            onCancel = { finish() },
                            onAddMachine = {
                                startActivity(Intent(this@ShareActivity, MainActivity::class.java).putExtra(Notifier.EXTRA_ROUTE, "machines/add"))
                                finish()
                            },
                        )
                    }
                }
            }
        }
    }

    private fun finishWith(outcome: ShareOutcome) {
        when (outcome) {
            is ShareOutcome.OpenChat -> {
                // Read access to the files goes to the chat with this Intent; the content itself waits in ShareInbox.
                val route = "chat/${outcome.session ?: "new"}"
                startActivity(
                    Intent(this, MainActivity::class.java)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                        .putExtra(Notifier.EXTRA_ROUTE, route)
                        .grantingRead(vm.state.value.content.uris, this),
                )
            }
            is ShareOutcome.Uploading ->
                Toast.makeText(this, getString(R.string.share_sending_to, outcome.machine.name), Toast.LENGTH_SHORT).show()
        }
        lifecycleScope.launch { finish() }
    }
}

/** An upload to Documents reports in a notification, which Android 13 and later show only once allowed. */
internal fun needsNotificationAnswer(context: Context, destination: ShareDestination): Boolean =
    Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && destination is ShareDestination.Documents &&
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED

/** The share screen, stateless. */
@Composable
fun ShareContent(
    state: ShareUiState,
    sending: Boolean,
    onMachine: (com.guaardvark.mobile.data.SavedMachine) -> Unit,
    onDestination: (ShareDestination) -> Unit,
    onSend: () -> Unit,
    onCancel: () -> Unit,
    onAddMachine: () -> Unit,
) {
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.share_title), style = MaterialTheme.typography.headlineSmall)
        if (!state.loaded) {
            CircularProgressIndicator()
            return@Column
        }
        if (state.content.isEmpty) {
            Text(stringResource(R.string.share_nothing))
            TextButton(onClick = onCancel) { Text(tr("common.close")) }
            return@Column
        }
        Card(Modifier.fillMaxWidth().testTag("sharePreview")) {
            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                state.content.fullText?.let { Text(it, maxLines = 4, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium) }
                if (state.files.isNotEmpty()) Text(pluralStringResource(R.plurals.share_files, state.files.size, state.files.size), style = MaterialTheme.typography.labelLarge)
                state.files.take(6).forEach { f ->
                    Text(listOfNotNull(f.name, formatSize(f.size).ifEmpty { null }).joinToString(" · "), style = MaterialTheme.typography.bodySmall,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                if (state.files.size > 6) Text("…", style = MaterialTheme.typography.bodySmall)
            }
        }
        if (state.machines.isEmpty()) {
            Text(stringResource(R.string.share_no_machine))
            Button(onClick = onAddMachine) { Text(stringResource(R.string.machine_add)) }
            TextButton(onClick = onCancel) { Text(tr("common.cancel")) }
            return@Column
        }
        Text(stringResource(R.string.share_machine), style = MaterialTheme.typography.titleSmall)
        state.machines.forEach { m ->
            Row(Modifier.fillMaxWidth().selectable(state.machine?.id == m.id, role = Role.RadioButton, onClick = { onMachine(m) }).testTag("shareMachine-${m.name}"),
                verticalAlignment = Alignment.CenterVertically) {
                RadioButton(state.machine?.id == m.id, null)
                Text(m.name)
            }
        }
        HorizontalDivider()
        Text(stringResource(R.string.share_destination), style = MaterialTheme.typography.titleSmall)
        Option(state.destination == ShareDestination.NewChat, stringResource(R.string.share_new_chat), "destNewChat") { onDestination(ShareDestination.NewChat) }
        if (state.sessions.isNotEmpty()) {
            Text(stringResource(R.string.share_existing_chat), style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(start = 12.dp))
            state.sessions.take(8).forEach { s ->
                Option(state.destination == ShareDestination.Chat(s.sessionId), s.preview.ifBlank { s.sessionId.take(8) }, "destChat-${s.sessionId}", indent = true) {
                    onDestination(ShareDestination.Chat(s.sessionId))
                }
            }
        }
        Option(state.destination == ShareDestination.Documents(null), tr("navigation.items.files"), "destDocuments") { onDestination(ShareDestination.Documents(null)) }
        if (state.projects.isNotEmpty()) {
            Text(stringResource(R.string.share_documents_project), style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(start = 12.dp))
            state.projects.forEach { p ->
                Option(state.destination == ShareDestination.Documents(p.id), p.name, "destProject-${p.id}", indent = true) { onDestination(ShareDestination.Documents(p.id)) }
            }
        }
        state.listsError?.let { e ->
            if (e is GxError.Refused) RefusalNotice(e, null) else Text(errorText(e), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }
        if (state.destination is ShareDestination.Documents) {
            Text(stringResource(if (state.content.fullText != null) R.string.share_documents_help_text else R.string.share_documents_help), style = MaterialTheme.typography.bodySmall)
        } else {
            Text(stringResource(R.string.share_chat_help), style = MaterialTheme.typography.bodySmall)
        }
        state.tooLarge.forEach { f ->
            Text(stringResource(R.string.share_too_large, f.name, formatSize(f.size)), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = onSend, enabled = state.canSend && !sending, modifier = Modifier.testTag("shareSend")) { Text(stringResource(R.string.share_send)) }
            TextButton(onClick = onCancel) { Text(tr("common.cancel")) }
        }
    }
}

@Composable
private fun Option(selected: Boolean, label: String, tag: String, indent: Boolean = false, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(start = if (indent) 12.dp else 0.dp).selectable(selected, role = Role.RadioButton, onClick = onClick).testTag(tag),
        verticalAlignment = Alignment.CenterVertically) {
        RadioButton(selected, null)
        Text(label, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}
