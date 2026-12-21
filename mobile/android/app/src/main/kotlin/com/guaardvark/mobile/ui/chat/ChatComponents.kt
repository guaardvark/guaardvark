package com.guaardvark.mobile.ui.chat

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.expand
import androidx.compose.ui.semantics.collapse
import androidx.compose.ui.semantics.semantics
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.text.selection.DisableSelection
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.outlined.PauseCircle
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.ui.text.style.TextOverflow
import com.guaardvark.mobile.ui.theme.GxStatus
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenu
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ExposedDropdownMenuAnchorType
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.chat.ApprovalAnswer
import com.guaardvark.mobile.chat.ApprovalCard
import com.guaardvark.mobile.chat.ChatTurn
import com.guaardvark.mobile.chat.MediaItem
import com.guaardvark.mobile.chat.MediaKind
import com.guaardvark.mobile.chat.ToolCallState
import com.guaardvark.mobile.chat.TurnStatus
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.EditStep
import com.guaardvark.mobile.net.PLAN_STEP_KINDS
import com.guaardvark.mobile.net.PlanDto
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** Turns a path the backend hands out ("/api/outputs/x.png") into a URL on the current machine. */
val LocalUrlResolver = staticCompositionLocalOf<(String) -> String> { { it } }

/** The machine's image loader; null shows no pictures (previews and tests). */
val LocalMachineImageLoader = staticCompositionLocalOf<coil3.ImageLoader?> { null }

/** What the plan card can do; PlanCard.jsx's buttons. */
data class PlanActions(
    val approve: (PlanDto, String) -> Unit = { _, _ -> },
    val reject: (PlanDto) -> Unit = {},
    val cont: (PlanDto, String) -> Unit = { _, _ -> },
    val replan: (PlanDto, String) -> Unit = { _, _ -> },
    val keepPlanning: () -> Unit = {},
    val edit: (PlanDto, String, List<EditStep>) -> Unit = { _, _, _ -> },
    val stop: () -> Unit = {},
)

@Composable
fun UserBubble(item: ChatItem.User) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
        Column(
            Modifier.padding(start = 48.dp)
                .background(MaterialTheme.colorScheme.primaryContainer, RoundedCornerShape(12.dp))
                .padding(12.dp),
        ) {
            item.imageUrls.forEach { MachineImage(it, null) }
            if (item.localImages > 0) Text(tr("chat.input.imagesSelected", "count" to item.localImages), style = MaterialTheme.typography.labelSmall)
            if (item.text.isNotEmpty()) SelectionContainer {
                MarkdownText(item.text, MaterialTheme.colorScheme.onPrimaryContainer, linkColor = MaterialTheme.colorScheme.onPrimaryContainer)
            }
        }
    }
}

@Composable
fun NoticeLine(item: ChatItem.Notice) {
    Text(
        item.text,
        style = MaterialTheme.typography.bodySmall,
        color = if (item.isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp),
    )
}

/** An assistant turn: status, reasoning, agent steps, tool cards, the reply, media, plan, indicators. */
@Composable
fun AssistantTurn(
    turn: ChatTurn,
    onAnswer: (ToolCallState, ApprovalCard, ApprovalAnswer) -> Unit,
    plan: PlanActions,
) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (!turn.finished) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
                Spacer(Modifier.width(8.dp))
                Text(
                    if (turn.pendingApprovals.isNotEmpty()) tr("chat.streaming.waitingApproval")
                    else turn.statusText ?: tr("chat.message.processing"),
                    style = MaterialTheme.typography.labelMedium,
                )
            }
        }
        turn.planStepTitle?.takeIf { !turn.finished }?.let { Text(it, style = MaterialTheme.typography.labelMedium) }
        if (turn.reasoning.isNotEmpty()) Collapsible(if (turn.finished) stringResource(R.string.chat_reasoning_done) else tr("chat.message.agentReasoning")) {
            Text(turn.reasoning, style = MaterialTheme.typography.bodySmall)
        }
        turn.agentSteps.forEach { s ->
            Text("${s.label}: ${s.reasoning}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        turn.toolCalls.forEach { tc -> ToolCard(tc, onAnswer) }
        val (text, inline) = splitImages(turn.content)
        if (text.isNotEmpty()) SelectionContainer { MarkdownText(text, MaterialTheme.colorScheme.onSurface) }
        val madeFrom = remember(turn.toolCalls) { turn.toolCalls.firstNotNullOfOrNull { toolSubject(it.params) } }
        (inline + turn.media).distinctBy { it.url }.forEach { Media(it, madeFrom) }
        turn.plan?.let { PlanCardView(it, plan) }
        if (turn.streamGap) Text(stringResource(R.string.chat_stream_gap), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary)
        if (turn.truncated) Text(tr("chat.message.outputLimit"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary)
        if (turn.synthesized) Text(
            tr("chat.synthesized.label"),
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.testTag("synthesizedLabel"),
        )
        if (turn.verified == false) Text(tr("chat.message.unverified"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary, modifier = Modifier.testTag("unverified"))
        turn.webSearchOffer?.let { Text(tr("chat.webSearchOffer.enableHint"), style = MaterialTheme.typography.labelSmall) }
        turn.selfAnalysis?.let { SelfAnalysis(it) }
        if (turn.status == TurnStatus.ABORTED) Text(stringResource(R.string.chat_stopped), style = MaterialTheme.typography.labelSmall)
        if (turn.status == TurnStatus.ERROR) {
            Text(tr("chat.streaming.error", "error" to (turn.error ?: "")), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("turnError"))
        }
        if (turn.finished && text.isNotEmpty()) ReplyActionBar(turn.requestId, text)
    }
}

@Composable
private fun SelfAnalysis(a: JsonObject) {
    val valid = (a["valid"] as? JsonArray)?.mapNotNull { ((it as? JsonObject)?.get("ref") as? JsonPrimitive)?.contentOrNull }.orEmpty()
    val invalid = (a["invalid"] as? JsonArray)?.mapNotNull { ((it as? JsonObject)?.get("ref") as? JsonPrimitive)?.contentOrNull }.orEmpty()
    if (valid.isEmpty() && invalid.isEmpty()) return
    FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(tr("chat.selfAnalysis.checked"), style = MaterialTheme.typography.labelSmall, modifier = Modifier.align(Alignment.CenterVertically))
        valid.forEach { LabelTag(it, mono = true) }
        invalid.forEach { LabelTag(tr("chat.selfAnalysis.notFound", "ref" to it)) }
    }
}

/** A word that describes something (a status, a checked name): it looks like a tag, not a button, because a tap does nothing. */
@Composable
private fun LabelTag(text: String, mono: Boolean = false) {
    androidx.compose.material3.Surface(
        shape = RoundedCornerShape(8.dp),
        border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        color = Color.Transparent,
    ) {
        Text(
            text, Modifier.padding(horizontal = 8.dp, vertical = 4.dp), style = MaterialTheme.typography.labelMedium,
            fontFamily = if (mono) FontFamily.Monospace else null, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun Collapsible(title: String, content: @Composable () -> Unit) {
    var open by remember { mutableStateOf(false) }
    Column {
        Text((if (open) "▾ " else "▸ ") + title, style = MaterialTheme.typography.labelMedium, modifier = Modifier.expander(open) { open = !open })
        if (open) content()
    }
}

/**
 * A tool the assistant used, in plain words: what it is doing ("Generate video" and the prompt),
 * a bar while it works, and how it ended. Waiting on an approval, it lists what the tool will be
 * given, one line each. The tool's raw parameters and output stay behind Technical details, for a
 * bug report; a tap on the card itself never opens them.
 */
@Composable
fun ToolCard(tc: ToolCallState, onAnswer: (ToolCallState, ApprovalCard, ApprovalAnswer) -> Unit) {
    var details by remember { mutableStateOf(false) }
    val colors = MaterialTheme.colorScheme
    Card(
        Modifier.fillMaxWidth().testTag("tool-${tc.tool}"),
        colors = CardDefaults.cardColors(containerColor = colors.surfaceContainerHigh),
    ) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                val mark = Modifier.size(18.dp)
                when {
                    tc.awaitingApproval -> Icon(Icons.Outlined.PauseCircle, null, mark, tint = GxStatus.working)
                    tc.pending -> CircularProgressIndicator(mark.padding(1.dp), strokeWidth = 2.dp)
                    tc.success == false -> Icon(Icons.Outlined.ErrorOutline, null, mark, tint = colors.error)
                    else -> Icon(Icons.Outlined.CheckCircle, null, mark, tint = GxStatus.ok)
                }
                Spacer(Modifier.width(8.dp))
                Text(
                    toolTitle(tc.tool) + if (tc.awaitingApproval) " · " + tr("chat.toolCall.needsApproval") else "",
                    style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f),
                )
                tc.durationMs?.takeIf { !tc.pending }?.let { Text(seconds(it), style = MaterialTheme.typography.labelSmall, color = colors.onSurfaceVariant) }
            }
            toolSubject(tc.params)?.let { Text(it, style = MaterialTheme.typography.bodyMedium, maxLines = 4, overflow = TextOverflow.Ellipsis, modifier = Modifier.testTag("toolSubject")) }
            if (tc.pending && !tc.awaitingApproval) {
                LinearProgressIndicator(Modifier.fillMaxWidth().testTag("toolWorking"))
                lastPlainLine(tc.outputChunks)?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = colors.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis) }
            }
            if (tc.awaitingApproval) {
                paramLines(tc.params).forEach { (k, v) ->
                    Text(buildAnnotatedString { withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append("$k: ") }; append(v) },
                        style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
                }
            }
            tc.approval?.let { card -> ApprovalBlock(tc, card, onAnswer) }
            if (!tc.pending && tc.success == false) {
                Text(tc.error ?: tr("chat.toolCall.unknownError"), color = colors.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.testTag("toolError"))
            }
            val raw = tc.params?.takeIf { it.toString() != "{}" } != null || tc.outputChunks.isNotEmpty() || !tc.output.isNullOrEmpty()
            if (raw) {
                Text(
                    (if (details) "▾ " else "▸ ") + stringResource(R.string.tool_technical_details),
                    style = MaterialTheme.typography.labelMedium, color = colors.onSurfaceVariant,
                    modifier = Modifier.expander(details) { details = !details }.testTag("toolDetails"),
                )
                if (details) {
                    tc.params?.takeIf { it.toString() != "{}" }?.let {
                        Text(tr("chat.toolCall.parameters") + ":", style = MaterialTheme.typography.labelSmall)
                        CodeBlock(it.toString())
                    }
                    if (tc.pending && tc.outputChunks.isNotEmpty()) {
                        Text(tr("chat.toolCall.outputStreaming"), style = MaterialTheme.typography.labelSmall)
                        CodeBlock(tc.outputChunks)
                    }
                    if (!tc.pending && !tc.output.isNullOrEmpty()) {
                        Text(tr("chat.toolCall.result"), style = MaterialTheme.typography.labelSmall)
                        CodeBlock(tc.output.orEmpty())
                    }
                }
            }
        }
    }
}

/** A tool's name as words: "generate_video" reads "Generate video". */
internal fun toolTitle(tool: String): String = tool.replace('_', ' ').replace('.', ' ').trim().replaceFirstChar { it.titlecase() }

/** The one thing a person reads to know what the tool works on: its prompt, query, text or path. */
internal fun toolSubject(params: kotlinx.serialization.json.JsonElement?): String? {
    val o = params as? JsonObject ?: return null
    return listOf("prompt", "query", "text", "message", "url", "path", "file_path", "title")
        .firstNotNullOfOrNull { k -> (o[k] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() } }
}

/** A tool's parameters as "Name: value" lines, short values only; objects and long lists stay in Technical details. */
internal fun paramLines(params: kotlinx.serialization.json.JsonElement?): List<Pair<String, String>> {
    val o = params as? JsonObject ?: return emptyList()
    return o.entries.mapNotNull { (k, v) ->
        val text = when (v) {
            is JsonPrimitive -> v.contentOrNull
            is JsonArray -> v.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.takeIf { it.size == v.size && it.size <= 6 }?.joinToString(", ")
            else -> null
        }?.takeIf { it.isNotBlank() } ?: return@mapNotNull null
        k.replace('_', ' ').replaceFirstChar { it.titlecase() } to text
    }.take(8)
}

/** The newest line a running tool printed, when it is a sentence rather than data. */
internal fun lastPlainLine(chunks: String): String? =
    chunks.lineSequence().map { it.trim() }.lastOrNull { it.isNotEmpty() }
        ?.takeUnless { it.startsWith("{") || it.startsWith("[") || it.startsWith("\"") }
        ?.take(160)

private fun seconds(ms: Double): String = if (ms < 1000) "${ms.toLong()} ms" else "%.1f s".format(ms / 1000)

/** The approval card: the consent wording for a consent-gated tool, else approve / always approve / reject. */
@Composable
private fun ApprovalBlock(tc: ToolCallState, card: ApprovalCard, onAnswer: (ToolCallState, ApprovalCard, ApprovalAnswer) -> Unit) {
    val ignored = card.ignored
    val answered = card.answer
    when {
        ignored != null -> Text(ignored, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.testTag("approvalIgnored"))
        answered != null -> Text(
            stringResource(
                when (answered) {
                    ApprovalAnswer.APPROVED -> R.string.approval_answered_approved
                    ApprovalAnswer.APPROVED_ALWAYS -> R.string.approval_answered_always
                    ApprovalAnswer.REJECTED -> R.string.approval_answered_rejected
                },
            ),
            style = MaterialTheme.typography.bodySmall,
        )
        card.consent -> Column(Modifier.testTag("consent-approval-card"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(tr("chat.toolCall.consentCopy"), style = MaterialTheme.typography.bodySmall)
            card.consentImageUrl?.let { MachineImage(it, tr("chat.toolCall.referenceAlt")) }
            card.consentPrompt?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { onAnswer(tc, card, ApprovalAnswer.APPROVED) }) { Text(tr("chat.toolCall.consentApprove")) }
                TextButton(onClick = { onAnswer(tc, card, ApprovalAnswer.REJECTED) }) { Text(tr("chat.toolCall.decline")) }
            }
        }
        else -> Column(Modifier.testTag("tool-approval-card"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            card.warning?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium) }
            card.reasoning?.takeIf { it != card.warning }?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            Text(tr("chat.toolCall.approvalPrompt"), style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { onAnswer(tc, card, ApprovalAnswer.APPROVED) }) { Text(tr("chat.toolCall.approve")) }
                OutlinedButton(onClick = { onAnswer(tc, card, ApprovalAnswer.APPROVED_ALWAYS) }) { Text(tr("chat.toolCall.alwaysApprove")) }
                TextButton(onClick = { onAnswer(tc, card, ApprovalAnswer.REJECTED) }) { Text(tr("chat.toolCall.reject")) }
            }
        }
    }
}

/** PlanCard.jsx: status, goal, steps, details, and the actions its status allows. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PlanCardView(plan: PlanDto, actions: PlanActions) {
    var editing by remember(plan.id, plan.revision) { mutableStateOf(false) }
    var goal by remember(plan.id, plan.revision) { mutableStateOf(plan.goal.orEmpty()) }
    var steps by remember(plan.id, plan.revision) { mutableStateOf(plan.steps.map { EditStep(it.title, it.action, it.kind, it.tools) }) }
    var details by remember { mutableStateOf(false) }
    val done = plan.steps.count { it.status == "done" }
    val running = plan.steps.firstOrNull { it.status == "running" }
    val status = when (plan.status) {
        "awaiting_approval" -> tr("chat.plan.status.awaiting")
        "executing" -> running?.let { tr("chat.plan.status.runningStep", "index" to it.index, "total" to plan.steps.size) } ?: tr("chat.plan.status.running")
        "paused" -> when (plan.pausedReason) {
            "step_failed" -> tr("chat.plan.status.pausedFailed")
            "interrupted" -> tr("chat.plan.status.pausedInterrupted")
            else -> tr("chat.plan.status.pausedStopped")
        }
        "done" -> tr("chat.plan.status.done", "done" to done, "total" to plan.steps.size)
        "rejected" -> tr("chat.plan.status.rejected")
        "superseded" -> tr("chat.plan.status.superseded")
        else -> plan.status
    }
    Card(
        Modifier.fillMaxWidth().testTag("plan-card").border(1.dp,
            if (plan.status == "awaiting_approval") MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant,
            RoundedCornerShape(12.dp)),
    ) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    if (plan.revision > 1) tr("chat.plan.titleRevision", "revision" to plan.revision) else tr("chat.plan.title"),
                    style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f),
                )
                LabelTag(status)
            }
            if (editing) {
                OutlinedTextField(goal, { goal = it }, Modifier.fillMaxWidth(), label = { Text(tr("chat.plan.goal")) })
                steps.forEachIndexed { i, s ->
                    OutlinedTextField(s.title, { v -> steps = steps.toMutableList().also { it[i] = s.copy(title = v) } },
                        Modifier.fillMaxWidth(), label = { Text(tr("chat.plan.stepTitle", "index" to i + 1)) })
                    var kindOpen by remember { mutableStateOf(false) }
                    ExposedDropdownMenuBox(kindOpen, { kindOpen = it }) {
                        OutlinedTextField(tr("chat.plan.kinds.${s.kind}"), {}, readOnly = true,
                            label = { Text(tr("chat.plan.stepKind")) },
                            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(kindOpen) },
                            modifier = Modifier.menuAnchor(ExposedDropdownMenuAnchorType.PrimaryNotEditable).fillMaxWidth())
                        ExposedDropdownMenu(kindOpen, { kindOpen = false }) {
                            PLAN_STEP_KINDS.forEach { k ->
                                DropdownMenuItem(text = { Text(tr("chat.plan.kinds.$k")) }, onClick = {
                                    steps = steps.toMutableList().also { it[i] = s.copy(kind = k) }; kindOpen = false
                                })
                            }
                        }
                    }
                    OutlinedTextField(s.action, { v -> steps = steps.toMutableList().also { it[i] = s.copy(action = v) } },
                        Modifier.fillMaxWidth(), minLines = 2, label = { Text(tr("chat.plan.stepAction")) })
                }
            } else {
                plan.goal?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                plan.steps.forEach { s ->
                    val mark = when (s.status) { "done" -> "✓"; "running" -> "…"; "failed" -> "✕"; "skipped" -> "↷"; "stopped" -> "■"; else -> "○" }
                    Column {
                        Text("$mark " + tr("chat.plan.stepHeading", "index" to s.index, "title" to s.title), style = MaterialTheme.typography.bodyMedium)
                        if (s.action.isNotEmpty()) Text(s.action, style = MaterialTheme.typography.bodySmall)
                        s.error?.let { Text(tr("chat.plan.stepFailed", "error" to it), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                    }
                }
            }
            plan.warnings.forEach { Text(it, color = MaterialTheme.colorScheme.tertiary, style = MaterialTheme.typography.bodySmall) }
            if (plan.checks.size + plan.risks.size + plan.questions.size > 0) {
                Text((if (details) "▾ " else "▸ ") + tr("chat.plan.details"), style = MaterialTheme.typography.labelMedium, modifier = Modifier.expander(details) { details = !details })
                if (details) {
                    listOf("chat.plan.checks" to plan.checks, "chat.plan.risks" to plan.risks, "chat.plan.questions" to plan.questions).forEach { (k, items) ->
                        if (items.isNotEmpty()) {
                            Text(tr(k), style = MaterialTheme.typography.labelMedium)
                            items.forEach { Text("• $it", style = MaterialTheme.typography.bodySmall) }
                        }
                    }
                }
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                when {
                    editing -> {
                        Button(onClick = { actions.edit(plan, goal, steps); editing = false }) { Text(tr("chat.plan.saveEdit")) }
                        TextButton(onClick = { editing = false }) { Text(tr("chat.plan.cancelEdit")) }
                    }
                    plan.status == "awaiting_approval" -> {
                        Button(onClick = { actions.approve(plan, "ask") }) { Text(tr("chat.plan.approve")) }
                        OutlinedButton(onClick = { actions.approve(plan, "allow_plan_tools") }) { Text(tr("chat.plan.approveAllow")) }
                        TextButton(onClick = actions.keepPlanning) { Text(tr("chat.plan.keepPlanning")) }
                        TextButton(onClick = { editing = true }) { Text(tr("chat.plan.edit")) }
                        TextButton(onClick = { actions.reject(plan) }) { Text(tr("chat.plan.reject")) }
                    }
                    plan.status == "executing" -> TextButton(onClick = actions.stop) { Text(tr("chat.plan.stop")) }
                    plan.status == "paused" -> {
                        Button(onClick = { actions.cont(plan, "retry") }) {
                            Text(if (plan.pausedReason == "step_failed") tr("chat.plan.retry") else tr("chat.plan.continue"))
                        }
                        if (plan.pausedReason == "step_failed") OutlinedButton(onClick = { actions.cont(plan, "skip") }) { Text(tr("chat.plan.skip")) }
                        val stuck = plan.steps.firstOrNull { it.status != "done" && it.status != "skipped" }
                        val prompt = stuck?.let { tr("chat.plan.replanPrompt", "index" to it.index, "title" to it.title, "error" to (it.error ?: "")) } ?: ""
                        TextButton(onClick = { actions.replan(plan, prompt) }) { Text(tr("chat.plan.replan")) }
                        TextButton(onClick = { actions.reject(plan) }) { Text(tr("chat.plan.drop")) }
                    }
                }
            }
        }
    }
}

/**
 * A picture, video or sound in a reply, shown as everywhere else in the app: the media, a tap that
 * opens it full screen, and Adjust, Retry, Save and Share under it. [prompt] is what the tool that
 * made it was given.
 */
@Composable
private fun Media(m: MediaItem, prompt: String?) {
    when (m.kind) {
        MediaKind.IMAGE -> Column(Modifier.testTag("chatImage")) {
            MachineImage(m.url, m.alt)
            com.guaardvark.mobile.ui.gallery.MediaActionBar(
                com.guaardvark.mobile.ui.gallery.rememberMediaActions("image", m.url, com.guaardvark.mobile.ui.gallery.nameOfPath(m.url), prompt),
            )
        }
        MediaKind.VIDEO -> com.guaardvark.mobile.ui.gallery.InlineMedia("video", m.url, m.caption, prompt)
        MediaKind.AUDIO -> com.guaardvark.mobile.ui.gallery.InlineMedia("audio", m.url, m.caption, prompt)
    }
}

/** A picture from the machine, through its own client (key, cookie, home-network checks). */
@Composable
fun MachineImage(url: String, alt: String?) {
    val resolve = LocalUrlResolver.current
    val loader = LocalMachineImageLoader.current
    if (loader == null) {
        Text(alt ?: url, style = MaterialTheme.typography.labelSmall)
        return
    }
    // With the machine known, the request's cache keys carry its id (CacheKeys.image).
    val media = com.guaardvark.mobile.ui.gallery.LocalMachineMedia.current
    AsyncImage(
        model = if (media.machineId != null) media.model(url) else resolve(url),
        contentDescription = alt,
        imageLoader = loader,
        modifier = Modifier.fillMaxWidth().heightIn(max = 360.dp).padding(vertical = 4.dp),
    )
}

internal const val CODE_DISPLAY_LIMIT = 8_000
private const val COPY_CONFIRM_MS = 2_000L

private fun copyToClipboard(context: Context, label: String, text: String) {
    (context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager)
        ?.setPrimaryClip(ClipData.newPlainText(label, text))
}

@Composable
private fun CopyAction(
    copied: Boolean,
    label: String,
    tag: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val tint = MaterialTheme.colorScheme.onSurfaceVariant
    val shown = if (copied) tr("chat.message.copied") else label
    Row(
        modifier
            .heightIn(min = 48.dp)
            .clip(RoundedCornerShape(8.dp))
            .clickable(role = Role.Button, onClickLabel = shown, onClick = onClick)
            .padding(horizontal = 8.dp, vertical = 6.dp)
            .testTag(tag),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Icon(
            if (copied) Icons.Outlined.Check else Icons.Outlined.ContentCopy,
            contentDescription = null,
            modifier = Modifier.size(16.dp),
            tint = tint,
        )
        Text(shown, style = MaterialTheme.typography.labelSmall, color = tint)
    }
}

@Composable
private fun ReplyActionBar(key: Any?, text: String) {
    val context = LocalContext.current
    var copied by remember(key, text) { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            delay(COPY_CONFIRM_MS)
            copied = false
        }
    }
    Row(Modifier.fillMaxWidth().testTag("replyActions"), horizontalArrangement = Arrangement.Start) {
        CopyAction(
            copied = copied,
            label = tr("chat.message.copy"),
            tag = "replyCopy",
            onClick = { copyToClipboard(context, "reply", text); copied = true },
        )
    }
}

/** Splits a fenced block into its optional language tag and code body. */
internal fun splitCodeFence(block: String): Pair<String?, String> {
    val nl = block.indexOf('\n')
    if (nl < 0) return null to block.trim()
    val lang = block.substring(0, nl).trim().takeWhile { !it.isWhitespace() }.take(32).ifBlank { null }
    return lang to block.substring(nl + 1).trimEnd()
}

private val CODE_LANGUAGE_NAMES = mapOf(
    "py" to "Python",
    "python" to "Python",
    "python3" to "Python",
    "sh" to "Shell",
    "shell" to "Shell",
    "zsh" to "Shell",
    "bash" to "Bash",
    "ts" to "TypeScript",
    "tsx" to "TypeScript",
    "typescript" to "TypeScript",
    "js" to "JavaScript",
    "jsx" to "JavaScript",
    "mjs" to "JavaScript",
    "cjs" to "JavaScript",
    "javascript" to "JavaScript",
    "json" to "JSON",
    "jsonc" to "JSON",
    "json5" to "JSON",
    "kt" to "Kotlin",
    "kts" to "Kotlin",
    "kotlin" to "Kotlin",
    "yml" to "YAML",
    "yaml" to "YAML",
    "html" to "HTML",
    "htm" to "HTML",
    "css" to "CSS",
    "sql" to "SQL",
)

/** Maps common code-fence tags to readable language names, falling back to the raw tag. */
internal fun codeLanguageName(tag: String?): String? {
    val clean = tag?.trim()?.takeIf { it.isNotEmpty() } ?: return null
    return CODE_LANGUAGE_NAMES[clean.lowercase(java.util.Locale.US)] ?: clean
}

@Composable
internal fun CodeBlock(text: String, language: String? = null) {
    val context = LocalContext.current
    val displayLanguage = codeLanguageName(language)
    val truncated = text.length > CODE_DISPLAY_LIMIT
    val shown = if (truncated) text.take(CODE_DISPLAY_LIMIT) else text
    var copied by remember(text) { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            delay(COPY_CONFIRM_MS)
            copied = false
        }
    }
    Column(
        Modifier.fillMaxWidth()
            .background(MaterialTheme.colorScheme.surfaceContainerLow, RoundedCornerShape(6.dp))
            .testTag("codeBlock"),
    ) {
        DisableSelection {
            Row(
                Modifier.fillMaxWidth().padding(start = 10.dp, end = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    displayLanguage.orEmpty(),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f).then(if (displayLanguage != null) Modifier.testTag("codeLanguage") else Modifier),
                )
                CopyAction(
                    copied = copied,
                    label = tr("chat.message.copy"),
                    tag = "codeCopy",
                    onClick = { copyToClipboard(context, displayLanguage ?: "code", text); copied = true },
                )
            }
        }
        Box(
            Modifier.fillMaxWidth()
                .horizontalScroll(rememberScrollState())
                .padding(start = 10.dp, end = 10.dp, bottom = 8.dp),
        ) {
            Text(shown, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, modifier = Modifier.testTag("codeBody"))
        }
        if (truncated) {
            DisableSelection {
                Text(
                    stringResource(R.string.chat_code_truncated, CODE_DISPLAY_LIMIT),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(start = 10.dp, end = 10.dp, bottom = 8.dp).testTag("codeTruncated"),
                )
            }
        }
    }
}

/**
 * Enough Markdown for chat replies: code fences, headings, bullets, **bold**,
 * `code`, [text](url) and bare http(s):// links. Anything else shows as written.
 */
@Composable
fun MarkdownText(
    text: String,
    color: androidx.compose.ui.graphics.Color,
    linkColor: androidx.compose.ui.graphics.Color = MaterialTheme.colorScheme.primary,
) {
    val uriHandler = LocalUriHandler.current
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        text.split("```").forEachIndexed { i, block ->
            if (i % 2 == 1) {
                val (language, code) = splitCodeFence(block)
                CodeBlock(code, language)
            } else if (block.isNotBlank()) {
                Text(
                    inline(block.trim('\n'), linkColor) { url -> runCatching { uriHandler.openUri(url) } },
                    color = color,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
    }
}

private fun inline(
    block: String,
    linkColor: androidx.compose.ui.graphics.Color,
    onOpenUrl: (String) -> Unit,
): AnnotatedString = buildAnnotatedString {
    val linkStyles = TextLinkStyles(style = SpanStyle(color = linkColor, textDecoration = TextDecoration.Underline))
    block.lines().forEachIndexed { n, raw ->
        if (n > 0) append('\n')
        // A rule between sections ("---") is a break here, not three dashes.
        var line = if (RULE.matches(raw)) "" else raw
        val heading = Regex("^#{1,6}\\s+").find(line)
        if (heading != null) line = line.substring(heading.range.last + 1)
        if (Regex("^\\s*[-*]\\s+").containsMatchIn(line)) line = "• " + line.replaceFirst(Regex("^\\s*[-*]\\s+"), "")
        val start = length
        var i = 0
        for (m in INLINE.findAll(line)) {
            append(line.substring(i, m.range.first))
            when {
                m.groupValues[1].isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(m.groupValues[1]) }
                m.groupValues[3].isNotEmpty() -> {
                    val url = m.groupValues[3]
                    withLink(LinkAnnotation.Url(url, linkStyles) { onOpenUrl(url) }) { append(m.groupValues[2]) }
                }
                m.groupValues[4].isNotEmpty() -> {
                    val (url, tail) = trimBareUrl(m.groupValues[4])
                    if (url.substringAfter("://", "").isNotEmpty()) {
                        withLink(LinkAnnotation.Url(url, linkStyles) { onOpenUrl(url) }) { append(url) }
                        append(tail)
                    } else {
                        append(m.groupValues[4])
                    }
                }
                m.groupValues[5].isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(m.groupValues[5]) }
                else -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(m.groupValues[6]) }
            }
            i = m.range.last + 1
        }
        append(line.substring(i))
        if (heading != null) addStyle(SpanStyle(fontWeight = FontWeight.Bold), start, length)
    }
}

private val TRAILING_URL_PUNCT = setOf('.', ',', ';', ':', '!', '?', '\'', '"')

/** Strips sentence punctuation and unmatched closing parens off the end of a bare URL. */
internal fun trimBareUrl(raw: String): Pair<String, String> {
    var end = raw.length
    while (end > 0) {
        val c = raw[end - 1]
        if (c in TRAILING_URL_PUNCT) {
            end--
        } else if (c == ')' && raw.substring(0, end).count { it == ')' } > raw.substring(0, end).count { it == '(' }) {
            end--
        } else {
            break
        }
    }
    return raw.substring(0, end) to raw.substring(end)
}

private val RULE = Regex("""^\s*([-*_])(\s*\1){2,}\s*$""")

/** Inline code, [text](url), bare http(s):// URL, bold, then italic between word-hugging asterisks. */
private val INLINE = Regex(
    """`([^`]+)`|\[([^\]]+)]\((https?://(?:[^\s()]+|\([^\s()]*\))+)\)|(https?://[^\s<>]+)|\*\*(.+?)\*\*|(?<![*\w])\*(?![\s*])([^*\n]+?)(?<![\s*])\*(?![*\w])""",
)

/** A message cut down to one plain line for a list row: no markdown marks, rules or line breaks. */
fun plainPreview(text: String): String = text
    .lineSequence().filterNot { RULE.matches(it) }.joinToString(" ")
    .replace(Regex("""!\[[^\]]*]\([^)]*\)"""), "")
    .replace(Regex("""\[([^\]]+)]\([^)]*\)"""), "$1")
    .replace(Regex("""(\*\*|__|`+)"""), "")
    .replace(Regex("""(?<![*\w])\*(?![\s*])([^*]+?)(?<![\s*])\*(?![*\w])"""), "$1")
    // A preview cut off mid-emphasis keeps the opening star and never gets its partner.
    .replace(Regex("""(?<![*\w])\*(?=\w)(?=[^*]*$)"""), "")
    .replace(Regex("""(^|\s)#{1,6}\s+"""), "$1")
    .replace(Regex("""\s+"""), " ")
    .trim()

/**
 * A row that opens and closes what is under it: at least 48 dp tall, and TalkBack hears it as a
 * button that says whether it is open.
 */
fun Modifier.expander(open: Boolean, toggle: () -> Unit): Modifier = this
    .heightIn(min = 48.dp)
    .clickable(role = androidx.compose.ui.semantics.Role.Button, onClick = toggle)
    .semantics {
        if (open) collapse { toggle(); true } else expand { toggle(); true }
    }
