package com.guaardvark.mobile.ui.approvals

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryScrollableTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.ui.common.edgeFade
import com.guaardvark.mobile.ui.jobs.localTime
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.OutreachDraftDto
import com.guaardvark.mobile.net.PublishDto
import com.guaardvark.mobile.net.ScanDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.StrongAuthResult
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.common.rememberStrongAuth
import androidx.compose.runtime.CompositionLocalProvider
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.ui.gallery.MediaStrip
import com.guaardvark.mobile.ui.gallery.KitItem
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** What the approvals page can ask for. */
data class ApprovalActions(
    val approvePublish: (PublishDto) -> Unit = {},
    val rejectPublish: (PublishDto, String) -> Unit = { _, _ -> },
    val cancelPublish: (PublishDto) -> Unit = {},
    val approveDraft: (OutreachDraftDto, String) -> Unit = { _, _ -> },
    val rejectDraft: (OutreachDraftDto) -> Unit = {},
    val openHeld: (Int) -> Unit = {},
    val closeHeld: () -> Unit = {},
    val approveHeld: (ScanDto, String) -> Unit = { _, _ -> },
    val rejectHeld: (ScanDto, String) -> Unit = { _, _ -> },
    val askAgain: (String) -> Unit = {},
    val openWeb: () -> Unit = {},
    val addKey: () -> Unit = {},
    val clearMessage: () -> Unit = {},
    val refresh: () -> Unit = {},
)

@Composable
fun ApprovalsScreen(
    onOpenWeb: () -> Unit,
    onAddKey: (String) -> Unit,
    onPair: () -> Unit,
    vm: ApprovalsViewModel = hiltViewModel(),
    voiceVm: VoiceTeamViewModel = hiltViewModel(),
) {
    val state by vm.state.collectAsStateWithLifecycle()
    val voice by voiceVm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.refresh() }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(lifecycle) {
        // An approval lapses in minutes, so the voice team's list is read again every few seconds while it is looked at.
        lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            voiceVm.refresh(checkKey = true)
            while (true) {
                delay(if (voiceVm.state.value.present) VOICE_REFRESH_MS else NO_VOICE_REFRESH_MS)
                voiceVm.refresh()
            }
        }
    }
    val prompt = rememberApprovalPrompt()
    val context = LocalContext.current
    val voiceActions = VoiceTeamActions(
        approve = { a -> voiceVm.approve(a) { r -> prompt.ask(r, { voiceVm.confirmed(r) }, voiceVm::notConfirmed) } },
        decline = voiceVm::decline,
        enroll = { voiceVm.enroll(it) },
        setUpBiometrics = { openBiometricSetup(context) },
        clearNote = voiceVm::clearNote,
        pair = onPair,
    )
    val strongAuth = rememberStrongAuth()
    var authMessage by remember { mutableStateOf<String?>(null) }
    val authTitle = stringResource(R.string.strong_auth_title)
    val unavailable = stringResource(R.string.strong_auth_unavailable)
    val failed = stringResource(R.string.strong_auth_failed)
    val approvedDone = tr("approvals.publishes.approvedDone")
    val rejectedDone = tr("approvals.publishes.rejectedDone")
    val cancelledDone = tr("approvals.publishes.cancelledDone")
    val outreachRejected = tr("approvals.outreach.rejected")
    val heldRejected = tr("approvals.held.rejected")
    val effects = mapOf(
        "apply" to tr("approvals.held.approvedApply"),
        "accept" to tr("approvals.held.approvedAccept"),
        "allow-again" to tr("approvals.held.approvedAllowAgain"),
    )
    val approvedNext = tr("approvals.outreach.approvedNext", "next" to "{next}")
    val actions = ApprovalActions(
        approvePublish = { vm.approvePublish(it, approvedDone) },
        rejectPublish = { p, r -> vm.rejectPublish(p, r, rejectedDone) },
        cancelPublish = { vm.cancelPublish(it, cancelledDone) },
        approveDraft = { d, t -> vm.approveDraft(d, t) { next -> approvedNext.replace("{next}", next ?: "").trim() } },
        rejectDraft = { vm.rejectDraft(it, outreachRejected) },
        openHeld = vm::openHeld,
        closeHeld = vm::closeHeld,
        // A held change writes code into the machine's checkout: the owner proves it is them first.
        approveHeld = { scan, note ->
            strongAuth.request(authTitle, scan.subject) { r ->
                when (r) {
                    StrongAuthResult.PASSED -> vm.approveHeld(scan, note, effects[scan.effect] ?: "")
                    StrongAuthResult.FAILED -> authMessage = failed
                    StrongAuthResult.UNAVAILABLE -> authMessage = unavailable
                }
            }
        },
        rejectHeld = { scan, note -> vm.rejectHeld(scan, note, heldRejected) },
        askAgain = { tool -> vm.askAgain(tool, "") },
        openWeb = onOpenWeb,
        addKey = { state.machine?.let { onAddKey(it.id) } },
        clearMessage = vm::clearMessage,
    )
    val media = rememberMachineMedia(state.machine?.id, remember(state.machine) { vm.clientNow() })
    CompositionLocalProvider(LocalMachineMedia provides media) {
        ApprovalsContent(state, actions.copy(refresh = { vm.pull() }), refreshing, voice, voiceActions)
    }
    authMessage?.let { msg ->
        AlertDialog(onDismissRequest = { authMessage = null }, text = { Text(msg) },
            confirmButton = { TextButton(onClick = { authMessage = null }) { Text(stringResource(android.R.string.ok)) } })
    }
}

private const val VOICE_REFRESH_MS = 4_000L

/** On a machine without McBeak: often enough to notice it being installed. */
private const val NO_VOICE_REFRESH_MS = 60_000L

/** The voice team's tab: first in the row, and there only when the machine runs McBeak. */
private const val VOICE_TAB = 5

/** The page, stateless, so it can be tested with any state. */
@Composable
fun ApprovalsContent(
    state: ApprovalsState,
    actions: ApprovalActions,
    refreshing: Boolean = false,
    voice: VoiceTeamState = VoiceTeamState(),
    voiceActions: VoiceTeamActions = VoiceTeamActions(),
) {
    var tab by rememberSaveable { mutableIntStateOf(0) }
    // Opens on the first list with something to read (posts waiting, or a refusal), so "nothing is waiting" is never
    // the first thing seen while another tab holds posts. A list still loading ahead of it is waited for.
    var settled by rememberSaveable { mutableStateOf(false) }
    val sections = listOf(state.publishes, state.outreach, state.held)
    val first = sections.indexOfFirst { it.rows.isNotEmpty() || it.error != null }
    val ready = first >= 0 && sections.take(first).none { it.loading }
    LaunchedEffect(first, ready) {
        if (!settled && ready) { tab = first; settled = true }
    }
    val hasVoice = voice.present
    // These lapse within minutes, so they come before the other lists until the person picks a tab; after that a line above the page says so.
    var picked by rememberSaveable { mutableStateOf(false) }
    val voiceWaits = voice.pending.isNotEmpty()
    LaunchedEffect(voiceWaits) { if (voiceWaits && !picked) { tab = VOICE_TAB; settled = true } }
    LaunchedEffect(hasVoice) { if (!hasVoice && tab == VOICE_TAB && voice.machine != null) { tab = 0; settled = false } }
    Column(Modifier.fillMaxSize()) {
        Text(tr("approvals.subtitle"), style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(12.dp))
        val strip = rememberScrollState()
        val position = if (tab == VOICE_TAB) 0 else if (hasVoice) tab + 1 else tab
        PrimaryScrollableTabRow(selectedTabIndex = position, modifier = Modifier.edgeFade(strip), scrollState = strip, edgePadding = 0.dp) {
            if (hasVoice || tab == VOICE_TAB) Tab(tab == VOICE_TAB, { tab = VOICE_TAB; settled = true; picked = true }, modifier = Modifier.testTag("voiceTab"), text = {
                Text(voice.pending.size.takeIf { it > 0 }?.let { stringResource(R.string.voice_tab_count, it) } ?: stringResource(R.string.voice_tab))
            })
            Tab(tab == 0, { tab = 0; settled = true; picked = true }, text = {
                Text(state.publishes.rows.size.takeIf { it > 0 }?.let { tr("approvals.tabs.publishesCount", "count" to it) } ?: tr("approvals.tabs.publishes"))
            })
            Tab(tab == 1, { tab = 1; settled = true; picked = true }, text = {
                Text(state.outreach.rows.size.takeIf { it > 0 }?.let { tr("approvals.tabs.outreachCount", "count" to it) } ?: tr("approvals.tabs.outreach"))
            })
            Tab(tab == 2, { tab = 2; settled = true; picked = true }, text = {
                Text(state.held.rows.size.takeIf { it > 0 }?.let { tr("approvals.tabs.codeCount", "count" to it) } ?: tr("approvals.tabs.code"))
            })
            Tab(tab == 3, { tab = 3; settled = true; picked = true }, text = { Text(tr("approvals.tabs.chatTools")) })
            Tab(tab == 4, { tab = 4; settled = true; picked = true }, text = { Text(tr("approvals.tabs.history")) })
        }
        if (voiceWaits && tab != VOICE_TAB) {
            TextButton(onClick = { tab = VOICE_TAB }, Modifier.fillMaxWidth().testTag("voiceWaits")) { Text(stringResource(R.string.notify_voice_team)) }
        }
        state.message?.let { m ->
            Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp)) {
                Text(m, color = if (state.messageIsError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary,
                    modifier = Modifier.weight(1f).testTag("approvalsMessage"))
                TextButton(onClick = actions.clearMessage) { Text(tr("common.dismiss")) }
            }
        }
        RefreshBox(refreshing, actions.refresh, Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            when (tab) {
                VOICE_TAB -> VoiceTeamSection(voice, voiceActions)
                0 -> SectionView(state.publishes, tr("approvals.publishes.emptyPending"), actions) { p -> PublishCard(p, state, actions) }
                1 -> SectionView(state.outreach, tr("approvals.outreach.empty"), actions) { d -> DraftCard(d, state.busy == "draft${d.id}", actions) }
                2 -> {
                    val detail = state.heldDetail
                    if (detail != null) HeldDetail(detail, state.busy == "scan${detail.id}", actions)
                    else SectionView(state.held, tr("approvals.held.empty"), actions) { s -> HeldRow(s, actions) }
                }
                3 -> SectionView(state.chatTools, tr("approvals.chatTools.empty"), actions) { t ->
                    Row(Modifier.fillMaxWidth()) {
                        Text(t, fontFamily = FontFamily.Monospace, modifier = Modifier.weight(1f))
                        OutlinedButton(onClick = { actions.askAgain(t) }, enabled = state.busy != "tool$t") { Text(tr("approvals.chatTools.askAgain")) }
                    }
                }
                else -> {
                    Text(stringResource(R.string.approvals_history_web))
                    Button(onClick = actions.openWeb) { Text(stringResource(R.string.open_in_web_ui)) }
                }
            }
        }
        }
    }
}

@Composable
private fun <T> SectionView(section: Section<T>, empty: String, actions: ApprovalActions, row: @Composable (T) -> Unit) {
    when {
        section.loading -> CircularProgressIndicator()
        section.error is GxError.Refused -> RefusalNotice(section.error, actions.addKey)
        section.error != null -> Text(errorText(section.error), color = MaterialTheme.colorScheme.error)
        section.rows.isEmpty() -> Text(empty, style = MaterialTheme.typography.bodyMedium)
        else -> section.rows.forEach { row(it) }
    }
}

@Composable
private fun PublishCard(p: PublishDto, state: ApprovalsState, actions: ApprovalActions) {
    var rejecting by remember { mutableStateOf(false) }
    val busy = state.busy == "publish${p.id}"
    Card(Modifier.fillMaxWidth().testTag("publish-${p.id}")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("${state.connectionName(p)} · ${platformName(p.platform)}", style = MaterialTheme.typography.labelLarge)
            p.title?.let { Text(it, style = MaterialTheme.typography.titleSmall) }
            Text(p.body ?: tr("approvals.noText"), style = MaterialTheme.typography.bodyMedium)
            p.scheduledAt?.let { Text(tr("approvals.publishes.scheduledAt", "when" to localTime(it)), style = MaterialTheme.typography.labelSmall) }
            if (p.aiDisclosure) Text(tr("approvals.publishes.aiLabel"), style = MaterialTheme.typography.labelSmall)
            PublishMedia(p)
            p.requestedBy?.let { Text(tr("approvals.publishes.requestedBy", "source" to it, "when" to (p.createdAt?.let(::localTime) ?: "")), style = MaterialTheme.typography.labelSmall) }
            HorizontalDivider()
            Text(
                if (p.scheduledAt != null) tr("approvals.publishes.approveSchedules", "when" to localTime(p.scheduledAt.orEmpty()), "account" to state.connectionName(p))
                else tr("approvals.publishes.approveSends", "account" to state.connectionName(p)),
                style = MaterialTheme.typography.bodySmall,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { actions.approvePublish(p) }, enabled = !busy) {
                    Text(if (busy) tr("approvals.working") else tr("approvals.publishes.approve"))
                }
                OutlinedButton(onClick = actions.openWeb, enabled = !busy) { Text(tr("approvals.publishes.edit")) }
                // One way to stop a post waiting here: Reject, which asks first and keeps a reason.
                // The machine's Cancel does the same to a waiting post, so it is not offered twice.
                TextButton(onClick = { rejecting = true }, enabled = !busy) { Text(tr("approvals.publishes.reject"), color = MaterialTheme.colorScheme.error) }
            }
        }
    }
    if (rejecting) {
        var reason by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { rejecting = false },
            title = { Text(tr("connections.rejectDialog.title")) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(tr("connections.rejectDialog.body"))
                    OutlinedTextField(reason, { reason = it }, label = { Text(tr("connections.rejectDialog.reasonLabel")) },
                        placeholder = { Text(tr("connections.rejectDialog.reasonPlaceholder")) }, modifier = Modifier.testTag("rejectReason"))
                }
            },
            confirmButton = { TextButton(onClick = { rejecting = false; actions.rejectPublish(p, reason.trim()) }) { Text(tr("connections.rejectDialog.reject")) } },
            dismissButton = { TextButton(onClick = { rejecting = false }) { Text(tr("connections.rejectDialog.keep")) } },
        )
    }
}

@Composable
private fun DraftCard(d: OutreachDraftDto, busy: Boolean, actions: ApprovalActions) {
    var text by remember(d.id) { mutableStateOf(d.draftText.orEmpty()) }
    Card(Modifier.fillMaxWidth().testTag("draft-${d.id}")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("${platformName(d.platform)} · ${d.action ?: ""}", style = MaterialTheme.typography.labelLarge)
            // The thread the post goes to opens in the browser, so it can be read before the post is approved.
            val uri = androidx.compose.ui.platform.LocalUriHandler.current
            d.targetUrl?.let { url ->
                val web = url.startsWith("https://") || url.startsWith("http://")
                Text(url, style = MaterialTheme.typography.labelMedium,
                    color = if (web) MaterialTheme.colorScheme.primary else androidx.compose.ui.graphics.Color.Unspecified,
                    textDecoration = if (web) androidx.compose.ui.text.style.TextDecoration.Underline else null,
                    modifier = if (web) Modifier.fillMaxWidth().clickable { runCatching { uri.openUri(url) } }.padding(vertical = 8.dp).testTag("draftLink-${d.id}") else Modifier)
            }
            d.gradeScore?.let { Text(tr("approvals.outreach.grade", "score" to it), style = MaterialTheme.typography.labelSmall) }
            OutlinedTextField(text, { text = it }, Modifier.fillMaxWidth(), label = { Text(tr("approvals.outreach.textLabel")) }, minLines = 3)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { actions.approveDraft(d, text) }, enabled = !busy && text.isNotBlank()) {
                    Text(if (busy) tr("approvals.working") else tr("approvals.outreach.approve"))
                }
                TextButton(onClick = { actions.rejectDraft(d) }, enabled = !busy) { Text(tr("approvals.outreach.reject")) }
                TextButton(onClick = actions.openWeb) { Text(tr("approvals.outreach.outreachPage")) }
            }
            Text(tr("approvals.outreach.approveNote"), style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun HeldRow(s: ScanDto, actions: ApprovalActions) {
    val kind = when {
        s.pendingFixId != null -> tr("approvals.held.kindEdit")
        s.landable -> tr("approvals.held.kindFile")
        s.source == "watch" -> tr("approvals.held.kindOnDisk")
        else -> s.source
    }
    Card(Modifier.fillMaxWidth().clickable { actions.openHeld(s.id) }.testTag("held-${s.id}")) {
        Column(Modifier.padding(12.dp)) {
            Text(s.subject, style = MaterialTheme.typography.titleSmall)
            Text(tr("approvals.held.listMeta", "kind" to kind, "count" to s.findings.size, "when" to (s.createdAt?.let(::localTime) ?: "")), style = MaterialTheme.typography.labelSmall)
            Text(tr("approvals.held.verdict.${s.verdict}"), color = if (s.verdict == "block") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.tertiary)
        }
    }
}

/** HeldChangesPanel's detail: findings, the change, a note, and approve behind the same confirmation. */
@Composable
private fun HeldDetail(s: ScanDto, busy: Boolean, actions: ApprovalActions) {
    var note by remember(s.id) { mutableStateOf("") }
    var confirming by remember(s.id) { mutableStateOf(false) }
    val blocked = s.verdict == "block"
    Column(Modifier.testTag("held-detail"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        TextButton(onClick = actions.closeHeld) { Text("← " + tr("approvals.tabs.code")) }
        Text(s.subject, style = MaterialTheme.typography.titleMedium)
        Text(tr("approvals.held.verdict.${s.verdict}") + " · " + s.source, style = MaterialTheme.typography.labelMedium)
        s.fix?.let { Text(tr("approvals.held.pendingFix", "id" to it.id), style = MaterialTheme.typography.labelSmall) }
        Text(tr("approvals.held.findingsHeading"), style = MaterialTheme.typography.titleSmall)
        s.findings.forEach { f ->
            val o = f as? JsonObject
            val msg = (o?.get("message") as? JsonPrimitive)?.contentOrNull ?: f.toString()
            val sev = (o?.get("severity") as? JsonPrimitive)?.contentOrNull
            Text("• ${sev?.let { "[$it] " } ?: ""}$msg", style = MaterialTheme.typography.bodySmall)
        }
        (s.fix?.diff ?: s.diff)?.let { diff ->
            Text(tr("approvals.held.changeHeading"), style = MaterialTheme.typography.titleSmall)
            Text(diff.take(20_000), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.horizontalScroll(rememberScrollState()))
        }
        if (s.effect == "accept") Text(tr("approvals.held.onDiskNote"), style = MaterialTheme.typography.bodySmall)
        if (s.effect == "allow-again") Text(tr("approvals.held.allowAgainNote"), style = MaterialTheme.typography.bodySmall)
        OutlinedTextField(note, { note = it }, Modifier.fillMaxWidth(), label = { Text(tr("approvals.held.note")) })
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { confirming = true }, enabled = !busy, modifier = Modifier.testTag("heldApprove")) {
                Text(
                    when {
                        blocked -> tr("approvals.held.approveDespiteBlock")
                        s.effect == "accept" -> tr("approvals.held.accept")
                        s.effect == "allow-again" -> tr("approvals.held.approve")
                        else -> tr("approvals.held.approveAndApply")
                    },
                )
            }
            TextButton(onClick = { actions.rejectHeld(s, note) }, enabled = !busy) { Text(tr("approvals.held.reject")) }
        }
    }
    if (confirming) {
        AlertDialog(
            onDismissRequest = { confirming = false },
            title = { Text(if (blocked) tr("approvals.held.confirmBlockedTitle") else tr("approvals.held.confirmApplyTitle")) },
            text = {
                Text(
                    when {
                        s.effect == "allow-again" -> tr("approvals.held.confirmAllowAgain")
                        blocked -> tr("approvals.held.confirmBlocked")
                        else -> tr("approvals.held.confirmApply")
                    } + "\n\n" + tr("approvals.held.findings") + ": " + s.findings.size,
                )
            },
            confirmButton = {
                TextButton(onClick = { confirming = false; actions.approveHeld(s, note) }, modifier = Modifier.testTag("heldConfirm")) {
                    Text(if (blocked) tr("approvals.held.approveDespiteBlock") else tr("approvals.held.approveAndApply"))
                }
            },
            dismissButton = { TextButton(onClick = { confirming = false }) { Text(tr("common.cancel")) } },
        )
    }
}

/** A platform id as its owner writes the name ("youtube" is YouTube); an unknown one reads as words with a capital. */
internal fun platformName(id: String): String = when (id.lowercase()) {
    "youtube" -> "YouTube"
    "wordpress" -> "WordPress"
    "tiktok" -> "TikTok"
    "linkedin" -> "LinkedIn"
    "x", "twitter" -> "X"
    "discord", "discord_webhook" -> "Discord"
    else -> id.replace('_', ' ').replaceFirstChar { it.titlecase() }
}

/** One file attached to a post, read from its media ref: the document it came from, its kind, its file name and its alt text. */
internal data class PostMedia(val documentId: Int?, val kind: String, val name: String, val alt: String? = null)

internal fun postMedia(refs: List<JsonElement>): List<PostMedia> = refs.mapNotNull { e ->
    val o = e as? JsonObject ?: return@mapNotNull null
    fun text(key: String) = (o[key] as? JsonPrimitive)?.contentOrNull
    val mime = text("mime").orEmpty()
    val kind = when {
        mime.startsWith("video/") -> "video"
        mime.startsWith("audio/") -> "audio"
        else -> "image"
    }
    val path = text("path").orEmpty()
    PostMedia((o["document_id"] as? JsonPrimitive)?.intOrNull, kind, path.substringAfterLast('/').ifBlank { kind }, text("alt_text")?.trim()?.ifEmpty { null })
}

/**
 * What the post will carry, shown before Approve by the media kit's rule: one file at the card's
 * width, several as a row of stills; a tap opens them full screen over this page. A file the machine
 * cannot name by document shows its file name.
 */
@Composable
private fun PublishMedia(p: PublishDto) {
    val files = remember(p.mediaRefs) { postMedia(p.mediaRefs) }
    if (files.isEmpty()) return
    val items = files.mapNotNull { m ->
        val id = m.documentId ?: return@mapNotNull null
        KitItem(m.kind, downloadPath(id), m.alt.orEmpty(), still = if (m.kind == "audio") null else "api/files/thumbnail?document_id=$id&size=640")
    }
    Column(Modifier.fillMaxWidth().testTag("publishMedia-${p.id}"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        MediaStrip(items)
        files.filter { it.documentId == null }.forEach { Text(it.name, style = MaterialTheme.typography.labelSmall) }
    }
}
