package com.guaardvark.mobile.ui.workpages

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.AiDisclosureDto
import com.guaardvark.mobile.net.ConnectionFullDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ProviderSpecDto
import com.guaardvark.mobile.net.PublishPreflightDto
import com.guaardvark.mobile.net.SocialPublishDto
import com.guaardvark.mobile.ui.jobs.localShortTime
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.time.ZoneId
import java.time.ZonedDateTime
import javax.inject.Inject

/** PostFields' values: the post as it will be sent. [scheduledIso] is the time with its offset. */
data class PostValues(
    val title: String = "",
    val body: String = "",
    val linkUrl: String = "",
    val tags: String = "",
    val aiDisclosure: Boolean = false,
    val scheduleOn: Boolean = false,
    val scheduledIso: String? = null,
)

/** PublishModal (new) or EditPublishDialog (an existing record that waits for approval). */
data class ComposerState(
    val connections: List<ConnectionFullDto> = emptyList(),
    val specs: Map<String, ProviderSpecDto> = emptyMap(),
    val selected: List<Int> = emptyList(),
    val visibilities: Map<Int, String> = emptyMap(),
    val values: PostValues = PostValues(),
    val initial: PostValues? = null,
    val record: SocialPublishDto? = null,
    val preflight: PublishPreflightDto? = null,
    val submitting: Boolean = false,
    val error: String? = null,
) {
    val editing: Boolean get() = record != null
    val targets: List<ConnectionFullDto> get() = if (record != null) connections.filter { it.id == record.connectionId } else selected.mapNotNull { id -> connections.firstOrNull { it.id == id && specs[it.provider] != null } }
    val targetSpecs: List<ProviderSpecDto> get() = record?.let { r -> listOfNotNull(specs[r.platform]) } ?: targets.mapNotNull { specs[it.provider] }

    /** The strictest declared limit across the targets (strictestLimit). */
    val charLimit: Int? get() = targetSpecs.mapNotNull { it.capabilities.maxTextChars?.takeIf { n -> n > 0 } }.minOrNull()
    val titleLimit: Int? get() = targetSpecs.mapNotNull { it.capabilities.maxTitleChars?.takeIf { n -> n > 0 } }.minOrNull()
    val supportsTitle: Boolean get() = targetSpecs.any { it.capabilities.supportsTitle }

    fun visibilityOf(c: ConnectionFullDto): String {
        val spec = specs[c.provider]
        return visibilities[c.id] ?: record?.visibility?.takeIf { record.connectionId == c.id && !it.isNullOrBlank() } ?: spec?.capabilities?.defaultVisibility.orEmpty()
    }

    val allViolations: List<String>
        get() = preflight?.let { p -> p.violations + p.perConnection.flatMap { (id, e) -> e.violations.map { v -> "${e.label ?: id}: $v" } } }.orEmpty()
}

private fun splitTags(t: String) = t.split(',').map { it.trim() }.filter { it.isNotEmpty() }

/** withDisclosureLine: the AI label as a line at the end of the text, added or removed with the switch. */
fun withDisclosureLine(body: String, on: Boolean, rule: AiDisclosureDto?): String {
    if (rule == null || rule.mechanism != "text" || rule.text.isEmpty()) return body
    val trimmed = body.trimEnd()
    val has = trimmed.endsWith(rule.text)
    return when {
        on && !has -> if (trimmed.isNotEmpty()) "$trimmed\n\n${rule.text}" else rule.text
        !on && has -> trimmed.dropLast(rule.text.length).trimEnd()
        else -> body
    }
}

@HiltViewModel
class SocialComposerViewModel @Inject constructor(store: MachineStore, connections: Connections) : MachineViewModel(store, connections) {
    private val _state = MutableStateFlow<ComposerState?>(null)
    val state: StateFlow<ComposerState?> = _state.asStateFlow()
    private var preflightJob: Job? = null

    fun openNew(connections: List<ConnectionFullDto>, specs: Map<String, ProviderSpecDto>) {
        _state.value = ComposerState(connections, specs)
    }

    /** editableValues: the record's fields as the dialog starts. */
    fun openEdit(record: SocialPublishDto, connections: List<ConnectionFullDto>, specs: Map<String, ProviderSpecDto>) {
        val start = PostValues(
            title = record.title.orEmpty(), body = record.body.orEmpty(), linkUrl = record.linkUrl.orEmpty(), tags = record.tags.joinToString(", "),
            aiDisclosure = record.aiDisclosure, scheduleOn = record.scheduledAt != null, scheduledIso = record.scheduledAt,
        )
        _state.value = ComposerState(connections, specs, values = start, initial = start, record = record,
            error = if (specs[record.platform] == null) "unavailable" else null)
        schedulePreflight()
    }

    fun close() { if (_state.value?.submitting != true) _state.value = null }

    fun toggleTarget(id: Int) {
        _state.update { s -> s?.copy(selected = if (id in s.selected) s.selected - id else s.selected + id) }
        schedulePreflight()
    }

    fun setVisibility(id: Int, v: String) { _state.update { s -> s?.copy(visibilities = s.visibilities + (id to v)) }; schedulePreflight() }

    fun change(f: (PostValues) -> PostValues) {
        _state.update { s ->
            s ?: return@update null
            val next = f(s.values)
            // Turning the AI label on or off writes or removes its line, so the text shows what goes out.
            val rule = s.targetSpecs.firstOrNull()?.capabilities?.aiDisclosure
            val body = if (s.editing && next.aiDisclosure != s.values.aiDisclosure) withDisclosureLine(next.body, next.aiDisclosure, rule) else next.body
            s.copy(values = next.copy(body = body))
        }
        schedulePreflight()
    }

    /** editChanges: only the fields that differ from where the dialog started. */
    private fun changes(s: ComposerState): JsonObject {
        val i = s.initial ?: return JsonObject(emptyMap())
        val v = s.values
        return buildJsonObject {
            if (v.body != i.body) put("body", v.body)
            if (v.title != i.title) put("title", v.title.ifEmpty { null }?.let { JsonPrimitive(it) } ?: JsonNull)
            if (v.linkUrl != i.linkUrl) put("link_url", v.linkUrl.trim().ifEmpty { null }?.let { JsonPrimitive(it) } ?: JsonNull)
            if (splitTags(v.tags) != splitTags(i.tags)) put("tags", JsonArray(splitTags(v.tags).map { JsonPrimitive(it) }))
            s.record?.connectionId?.let { cid -> s.visibilities[cid]?.let { vis -> if (vis != s.record.visibility) put("visibility", vis) } }
            if (v.aiDisclosure != i.aiDisclosure) put("ai_disclosure", v.aiDisclosure)
            if (v.scheduleOn != i.scheduleOn || (v.scheduleOn && v.scheduledIso != i.scheduledIso)) {
                put("scheduled_at", if (v.scheduleOn) v.scheduledIso?.let { JsonPrimitive(it) } ?: JsonNull else JsonNull)
            }
        }
    }

    private fun newPayload(s: ComposerState): JsonObject = buildJsonObject {
        put("connection_ids", JsonArray(s.selected.map { JsonPrimitive(it) }))
        put("document_ids", JsonArray(emptyList()))
        put("body", s.values.body)
        put("title", if (s.supportsTitle) JsonPrimitive(s.values.title) else JsonNull)
        put("visibilities", JsonObject(s.targets.associate { it.id.toString() to JsonPrimitive(s.visibilityOf(it)) as JsonElement }))
        put("scheduled_at", if (s.values.scheduleOn) s.values.scheduledIso?.let { JsonPrimitive(it) } ?: JsonNull else JsonNull)
        put("ai_disclosure", s.values.aiDisclosure)
        put("post_options", JsonObject(emptyMap()))
    }

    /** The composer's preflight, 400 ms after the last change (useDebounced). */
    private fun schedulePreflight() {
        preflightJob?.cancel()
        preflightJob = viewModelScope.launch {
            delay(400)
            val s = _state.value ?: return@launch
            val c = client() ?: return@launch
            val r = runCatching {
                if (s.record != null) c.on(c.social, "/api/connections/publishes/${s.record.id}/preflight") { editPreflight(s.record.id, changes(s)) }
                else if (s.selected.isEmpty()) null
                else c.on(c.social, "/api/connections/publish/preflight") { preflight(newPayload(s)) }
            }.getOrNull()
            _state.update { it?.copy(preflight = r) }
        }
    }

    /** handlePublish or handleSave; [done] gets the page's message. */
    fun submit(done: (Msg) -> Unit) = viewModelScope.launch {
        val s = _state.value ?: return@launch
        val c = client() ?: return@launch
        _state.update { it?.copy(submitting = true, error = null) }
        try {
            if (s.record != null) {
                val body = JsonObject(changes(s) + mapOf("revision" to JsonPrimitive(s.record.revision), "edited_by" to JsonPrimitive("ui")))
                c.on(c.social, "/api/connections/publishes/${s.record.id}") { edit(s.record.id, body) }
                _state.value = null
                done(Msg.of("social.posts.saved"))
            } else {
                val payload = JsonObject(newPayload(s) + mapOf("tags" to JsonArray(splitTags(s.values.tags).map { JsonPrimitive(it) }), "requested_by" to JsonPrimitive("ui")))
                val r = c.on(c.social, "/api/connections/publish") { publish(payload) }
                val count = (r["count"] as? JsonPrimitive)?.content?.toIntOrNull() ?: s.selected.size
                val needsApproval = (r["requires_approval"] as? JsonPrimitive)?.content == "true"
                val scheduled = s.values.scheduleOn && s.values.scheduledIso != null
                _state.value = null
                done(Msg.of(when {
                    needsApproval && scheduled -> "dialogs.publish.scheduledForApproval"
                    needsApproval -> "dialogs.publish.queuedForApproval"
                    scheduled -> "dialogs.publish.scheduled"
                    else -> "dialogs.publish.publishing"
                }, "count" to count))
            }
        } catch (e: GxError) {
            _state.update { it?.copy(submitting = false, error = e.message) }
        }
    }
}

/** A date, then a time, as the web UI's datetime-local field takes it; returns ISO with the offset. */
fun pickDateTime(context: android.content.Context, initialIso: String?, onPicked: (String) -> Unit) {
    val start = initialIso?.let { runCatching { ZonedDateTime.parse(it).withZoneSameInstant(ZoneId.systemDefault()) }.getOrNull() }
        ?: ZonedDateTime.now().plusHours(2).withMinute(0).withSecond(0).withNano(0)
    DatePickerDialog(context, { _, y, m, d ->
        TimePickerDialog(context, { _, h, min ->
            onPicked(ZonedDateTime.of(y, m + 1, d, h, min, 0, 0, ZoneId.systemDefault()).toOffsetDateTime().toString())
        }, start.hour, start.minute, android.text.format.DateFormat.is24HourFormat(context)).show()
    }, start.year, start.monthValue - 1, start.dayOfMonth).show()
}

/** PublishModal and EditPublishDialog as one sheet over PostFields. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ComposerSheet(onDone: (Msg) -> Unit, vm: SocialComposerViewModel) {
    val s by vm.state.collectAsStateWithLifecycle()
    val st = s ?: return
    val context = LocalContext.current
    val v = st.values
    val busy = st.submitting
    val platformLabel = st.record?.let { st.specs[it.platform]?.label ?: it.platform }
    ModalBottomSheet(onDismissRequest = vm::close, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).imePadding().navigationBarsPadding().padding(horizontal = 18.dp).padding(bottom = 16.dp).testTag("composer"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(if (st.editing) tr("connections.editDialog.title") else tr("dialogs.publish.newPost"), style = MaterialTheme.typography.titleLarge)
            if (st.error == "unavailable") {
                Text(tr("connections.editDialog.unavailable", "platform" to (st.record?.platform ?: "")), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = vm::close) { Text(tr("connections.editDialog.cancel")) }
                return@Column
            }
            st.error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            if (st.record != null) {
                val acct = st.connections.firstOrNull { it.id == st.record.connectionId }?.let { it.displayName ?: it.handle ?: it.accountSlug }
                Text(listOfNotNull(acct, platformLabel).joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                st.record.requestedBy?.let { by -> tr("connections.publishEdit.draftedBy.$by").takeIf { !it.startsWith("connections.") } }?.let { drafted ->
                    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
                        Text(tr("connections.editDialog.draftedNote", "drafted" to drafted), Modifier.padding(10.dp), style = MaterialTheme.typography.bodySmall)
                    }
                }
            } else {
                if (st.connections.isEmpty()) Text(tr("dialogs.publish.noAccounts"), style = MaterialTheme.typography.bodySmall)
                Text(tr("dialogs.publish.destinations"), style = MaterialTheme.typography.titleSmall)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    st.connections.forEach { conn ->
                        val problems = st.preflight?.perConnection?.get(conn.id.toString())?.violations.orEmpty()
                        val on = conn.id in st.selected
                        FilterChip(on, { vm.toggleTarget(conn.id) }, enabled = conn.enabled && conn.hasCredentials && !busy,
                            label = { Text(conn.displayName ?: conn.handle ?: conn.provider, color = if (on && problems.isNotEmpty()) MaterialTheme.colorScheme.error else androidx.compose.ui.graphics.Color.Unspecified) })
                    }
                }
                st.connections.filter { !it.hasCredentials || !it.enabled }.forEach { conn ->
                    Text("${conn.displayName ?: conn.provider}: " + if (!conn.hasCredentials) tr("dialogs.publish.noCredentials") else tr("dialogs.publish.disabled"),
                        style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                HorizontalDivider()
            }
            // PostFields
            val specs = st.targetSpecs
            if (st.supportsTitle) {
                val requiredBy = specs.filter { it.capabilities.requiresTitle }.map { it.label.ifEmpty { it.provider } }
                OutlinedTextField(v.title, { t -> vm.change { it.copy(title = t) } }, Modifier.fillMaxWidth(), label = { Text(tr("social.postFields.title")) },
                    isError = st.titleLimit?.let { v.title.trim().length > it } == true, enabled = !busy,
                    supportingText = st.titleLimit?.let { lim -> { Text(tr("social.postFields.charactersOfLimit", "count" to v.title.trim().length, "limit" to lim)) } })
                if (requiredBy.isNotEmpty()) Text(tr("social.postFields.requiredFor", "targets" to requiredBy.joinToString(", ")), style = MaterialTheme.typography.labelSmall)
            }
            val over = st.charLimit?.let { v.body.length > it } == true
            OutlinedTextField(
                v.body, { t -> vm.change { it.copy(body = t) } }, Modifier.fillMaxWidth().testTag("postBody"),
                label = { Text(if (st.record?.mediaRefs?.isNotEmpty() == true) tr("connections.editDialog.caption") else tr("social.postFields.text")) },
                minLines = 4, isError = over, enabled = !busy,
                supportingText = { Text(st.charLimit?.let { tr("social.postFields.charactersOfLimit", "count" to v.body.length, "limit" to it) } ?: tr("social.postFields.characters", "count" to v.body.length)) },
            )
            if (st.editing && (specs.any { it.capabilities.supportsLink } || st.record?.linkUrl != null)) {
                OutlinedTextField(v.linkUrl, { t -> vm.change { it.copy(linkUrl = t) } }, Modifier.fillMaxWidth(), label = { Text(tr("social.postFields.link")) },
                    supportingText = { Text(tr("social.postFields.linkHelp")) }, singleLine = true, enabled = !busy)
            }
            if (specs.any { it.capabilities.supportsTags }) {
                OutlinedTextField(v.tags, { t -> vm.change { it.copy(tags = t) } }, Modifier.fillMaxWidth(), label = { Text(tr("social.postFields.tags")) },
                    supportingText = { Text(tr("social.postFields.tagsHelp")) }, singleLine = true, enabled = !busy)
            }
            // Visibility per target; one the provider holds back until its switch is on is shown with its reason.
            st.targets.forEach { conn ->
                val spec = st.specs[conn.provider] ?: return@forEach
                val choices = spec.capabilities.visibilities
                if (choices.size > 1) {
                    val optIn = spec.capabilities.publicOptIn
                    val held = if (optIn != null && conn.publicOptIn?.on != true) optIn.visibilities else emptyList()
                    Text(if (st.targets.size > 1) tr("social.postFields.visibilityOn", "target" to (conn.displayName ?: spec.label)) else tr("social.postFields.visibility"),
                        style = MaterialTheme.typography.labelMedium)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        choices.forEach { c -> FilterChip(st.visibilityOf(conn) == c, { vm.setVisibility(conn.id, c) }, enabled = !busy && c !in held, label = { Text(c) }) }
                    }
                    if (held.isNotEmpty() && optIn != null) Text(optIn.refusal, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                } else if (choices.size == 1) {
                    val named = choices[0].replaceFirstChar { it.uppercase() }
                    Text(tr("social.platformRules.fixedVisibilityOne", "visibility" to named, "targets" to (conn.displayName ?: spec.label)),
                        style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            val required = st.preflight?.perConnection?.values?.filter { it.aiDisclosure?.required == true }.orEmpty()
            val locked = st.editing && required.isNotEmpty()
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("social.postFields.aiLabel"), Modifier.weight(1f))
                Switch(locked || v.aiDisclosure, { on -> vm.change { it.copy(aiDisclosure = on) } }, enabled = !locked && !busy)
            }
            required.forEach { e -> Text(tr("social.postFields.alwaysOn", "target" to (e.label ?: ""), "rule" to (e.aiDisclosure?.rule ?: "")), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            val refusal = specs.firstOrNull { it.capabilities.scheduleRefusal.isNotBlank() }?.capabilities?.scheduleRefusal.orEmpty()
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("social.postFields.schedule"), Modifier.weight(1f))
                Switch(v.scheduleOn, { on ->
                    if (on && v.scheduledIso == null) pickDateTime(context, null) { iso -> vm.change { it.copy(scheduleOn = true, scheduledIso = iso) } }
                    else vm.change { it.copy(scheduleOn = on) }
                }, enabled = !busy && (refusal.isEmpty() || v.scheduleOn))
            }
            if (refusal.isNotEmpty()) Text(refusal, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (v.scheduleOn) {
                OutlinedButton(onClick = { pickDateTime(context, v.scheduledIso) { iso -> vm.change { it.copy(scheduledIso = iso) } } }, enabled = !busy) {
                    Text(tr("social.postFields.goesOutAt") + ": " + (v.scheduledIso?.let(::localShortTime) ?: "—"))
                }
                Text(if (st.editing) tr("connections.editDialog.scheduleHelp") else tr("social.postFields.scheduleHelp"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                st.preflight?.perConnection?.values?.mapNotNull { e -> e.schedule?.note?.let { "${e.label}: $it" } }?.forEach {
                    Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            if (st.editing) {
                val entry = st.preflight?.perConnection?.values?.firstOrNull()
                val checked = v.body
                entry?.body?.takeIf { it != checked }?.let { goesOut ->
                    Text(tr("connections.editDialog.goesOutAs", "platform" to (platformLabel ?: "")), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) { Text(goesOut, Modifier.padding(10.dp), style = MaterialTheme.typography.bodySmall) }
                }
                specs.firstOrNull()?.capabilities?.rateLimits?.forEach { Text(SocialRules.rateLimit(it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            }
            if (st.allViolations.isNotEmpty()) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        st.allViolations.forEach { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onTertiaryContainer) }
                    }
                }
            }
            if (st.editing) Text(tr("connections.editDialog.savingNote"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                TextButton(onClick = vm::close, enabled = !busy) { Text(if (st.editing) tr("connections.editDialog.cancel") else tr("dialogs.shared.cancel")) }
                val canSubmit = !busy && !over && st.allViolations.isEmpty() && (!v.scheduleOn || v.scheduledIso != null) &&
                    if (st.editing) st.initial != v || st.visibilities.isNotEmpty() else st.selected.isNotEmpty()
                Button(onClick = { vm.submit(onDone) }, enabled = canSubmit, modifier = Modifier.testTag("submitPost")) {
                    if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                    else Text(if (st.editing) tr("connections.editDialog.save") else if (v.scheduleOn) tr("dialogs.publish.schedule") else tr("dialogs.publish.publish"))
                }
            }
        }
    }
}
