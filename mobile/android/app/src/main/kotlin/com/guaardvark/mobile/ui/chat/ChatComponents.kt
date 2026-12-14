package com.guaardvark.mobile.ui.chat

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
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.AssistChip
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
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
            if (item.text.isNotEmpty()) SelectionContainer { MarkdownText(item.text, MaterialTheme.colorScheme.onPrimaryContainer) }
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
        (inline + turn.media).distinctBy { it.url }.forEach { Media(it) }
        turn.plan?.let { PlanCardView(it, plan) }
        if (turn.streamGap) Text(stringResource(R.string.chat_stream_gap), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary)
        if (turn.truncated) Text(tr("chat.message.outputLimit"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary)
        if (turn.synthesized) AssistChip(onClick = {}, label = { Text(tr("chat.synthesized.label")) })
        if (turn.verified == false) Text(tr("chat.message.unverified"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary, modifier = Modifier.testTag("unverified"))
        turn.webSearchOffer?.let { Text(tr("chat.webSearchOffer.enableHint"), style = MaterialTheme.typography.labelSmall) }
        turn.selfAnalysis?.let { SelfAnalysis(it) }
        if (turn.status == TurnStatus.ABORTED) Text(stringResource(R.string.chat_stopped), style = MaterialTheme.typography.labelSmall)
        if (turn.status == TurnStatus.ERROR) {
            Text(tr("chat.streaming.error", "error" to (turn.error ?: "")), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("turnError"))
        }
    }
}

@Composable
private fun SelfAnalysis(a: JsonObject) {
    val valid = (a["valid"] as? JsonArray)?.mapNotNull { ((it as? JsonObject)?.get("ref") as? JsonPrimitive)?.contentOrNull }.orEmpty()
    val invalid = (a["invalid"] as? JsonArray)?.mapNotNull { ((it as? JsonObject)?.get("ref") as? JsonPrimitive)?.contentOrNull }.orEmpty()
    if (valid.isEmpty() && invalid.isEmpty()) return
    FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(tr("chat.selfAnalysis.checked"), style = MaterialTheme.typography.labelSmall, modifier = Modifier.align(Alignment.CenterVertically))
        valid.forEach { AssistChip(onClick = {}, label = { Text(it, fontFamily = FontFamily.Monospace) }) }
        invalid.forEach { AssistChip(onClick = {}, label = { Text(tr("chat.selfAnalysis.notFound", "ref" to it)) }) }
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

/** ToolCallCard.jsx: name, parameters, output; with an approval card while one waits. */
@Composable
fun ToolCard(tc: ToolCallState, onAnswer: (ToolCallState, ApprovalCard, ApprovalAnswer) -> Unit) {
    var open by remember { mutableStateOf(tc.awaitingApproval) }
    Card(
        Modifier.fillMaxWidth().testTag("tool-${tc.tool}"),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh),
    ) {
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.expander(open) { open = !open }, verticalAlignment = Alignment.CenterVertically) {
                val mark = when {
                    tc.awaitingApproval -> "⏸"
                    tc.pending -> "…"
                    tc.success == false -> "✕"
                    else -> "✓"
                }
                Text("$mark ${tc.tool}" + if (tc.awaitingApproval) " " + tr("chat.toolCall.needsApproval") else "",
                    style = MaterialTheme.typography.labelLarge, modifier = Modifier.weight(1f))
                tc.durationMs?.let { Text("${it.toLong()} ms", style = MaterialTheme.typography.labelSmall) }
            }
            tc.approval?.let { card -> ApprovalBlock(tc, card, onAnswer) }
            if (open || tc.awaitingApproval) {
                tc.params?.takeIf { it.toString() != "{}" }?.let {
                    Text(tr("chat.toolCall.parameters") + ":", style = MaterialTheme.typography.labelSmall)
                    CodeBlock(it.toString())
                }
                if (tc.outputChunks.isNotEmpty() && tc.pending) {
                    Text(tr("chat.toolCall.outputStreaming"), style = MaterialTheme.typography.labelSmall)
                    CodeBlock(tc.outputChunks)
                }
                if (!tc.pending) {
                    Text(tr("chat.toolCall.result"), style = MaterialTheme.typography.labelSmall)
                    when {
                        tc.success == false -> Text(tc.error ?: tr("chat.toolCall.unknownError"), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                        tc.output.isNullOrEmpty() -> Text(tr("chat.toolCall.successNoOutput"), style = MaterialTheme.typography.bodySmall)
                        else -> CodeBlock(tc.output.orEmpty())
                    }
                }
            }
        }
    }
}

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
                AssistChip(onClick = {}, label = { Text(status) })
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

@Composable
private fun Media(m: MediaItem) {
    when (m.kind) {
        MediaKind.IMAGE -> MachineImage(m.url, m.alt)
        MediaKind.VIDEO, MediaKind.AUDIO -> {
            val resolve = LocalUrlResolver.current
            val context = androidx.compose.ui.platform.LocalContext.current
            OutlinedButton(onClick = {
                runCatching {
                    context.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, resolve(m.url).toUri()))
                }
            }) { Text((if (m.kind == MediaKind.VIDEO) tr("chat.generatedMedia.video") else tr("chat.generatedMedia.audio")) + (m.caption?.takeIf { it.isNotEmpty() }?.let { ": $it" } ?: "")) }
        }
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

@Composable
private fun CodeBlock(text: String) {
    Box(
        Modifier.fillMaxWidth()
            .background(MaterialTheme.colorScheme.surfaceContainerLow, RoundedCornerShape(6.dp))
            .horizontalScroll(rememberScrollState())
            .padding(8.dp),
    ) {
        Text(text.take(8000), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
    }
}

/**
 * Enough Markdown for chat replies: code fences, headings, bullets, **bold**
 * and `code`. Anything else shows as written.
 */
@Composable
fun MarkdownText(text: String, color: androidx.compose.ui.graphics.Color) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        text.split("```").forEachIndexed { i, block ->
            if (i % 2 == 1) {
                CodeBlock(block.substringAfter('\n', block).trimEnd())
            } else if (block.isNotBlank()) {
                Text(inline(block.trim('\n')), color = color, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

private fun inline(block: String): AnnotatedString = buildAnnotatedString {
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
                m.groupValues[1].isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(m.groupValues[1]) }
                m.groupValues[2].isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(m.groupValues[2]) }
                else -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(m.groupValues[3]) }
            }
            i = m.range.last + 1
        }
        append(line.substring(i))
        if (heading != null) addStyle(SpanStyle(fontWeight = FontWeight.Bold), start, length)
    }
}

private val RULE = Regex("""^\s*([-*_])(\s*\1){2,}\s*$""")

/** Bold, code, then italic between single asterisks that hug their words (so "2 * 3 * 4" stays as written). */
private val INLINE = Regex("""\*\*(.+?)\*\*|`([^`]+)`|(?<![*\w])\*(?![\s*])([^*\n]+?)(?<![\s*])\*(?![*\w])""")

/** A message cut down to one plain line for a list row: no markdown marks, rules or line breaks. */
fun plainPreview(text: String): String = text
    .lineSequence().filterNot { RULE.matches(it) }.joinToString(" ")
    .replace(Regex("""!\[[^\]]*]\([^)]*\)"""), "")
    .replace(Regex("""\[([^\]]+)]\([^)]*\)"""), "$1")
    .replace(Regex("""(\*\*|__|`+)"""), "")
    .replace(Regex("""(?<![*\w])\*(?![\s*])([^*]+?)(?<![\s*])\*(?![*\w])"""), "$1")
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
