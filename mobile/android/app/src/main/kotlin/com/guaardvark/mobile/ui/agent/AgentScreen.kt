package com.guaardvark.mobile.ui.agent

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.guaardvark.mobile.R
import com.guaardvark.mobile.agent.AttemptState
import com.guaardvark.mobile.agent.LearningEvent
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.DemonstrationDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText

data class AgentActions(
    val streaming: (Boolean) -> Unit = {},
    val fps: (Int) -> Unit = {},
    val startRecording: (String) -> Unit = {},
    val stopRecording: () -> Unit = {},
    val attempt: (DemonstrationDto) -> Unit = {},
    val deleteDemo: (DemonstrationDto) -> Unit = {},
    val answer: (String) -> Unit = {},
    val confirm: () -> Unit = {},
    val correct: () -> Unit = {},
    val review: (String) -> Unit = {},
    val addKey: () -> Unit = {},
    val clearError: () -> Unit = {},
)

@Composable
fun AgentScreen(onAddKey: (String) -> Unit, vm: AgentViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val owner = LocalLifecycleOwner.current
    // Capture runs only while the screen is resumed: not with the app in the background or the screen off.
    DisposableEffect(owner) {
        vm.enter()
        val obs = LifecycleEventObserver { _, e ->
            when (e) {
                Lifecycle.Event.ON_RESUME -> vm.setActive(true)
                Lifecycle.Event.ON_PAUSE -> vm.setActive(false)
                else -> Unit
            }
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(true)
        onDispose {
            owner.lifecycle.removeObserver(obs)
            vm.leave()
        }
    }
    AgentContent(state, AgentActions(
        streaming = vm::setStreaming, fps = vm::setFps, startRecording = { vm.startRecording(it) }, stopRecording = { vm.stopRecording() },
        attempt = { vm.attempt(it) }, deleteDemo = { vm.deleteDemo(it) }, answer = vm::answer, confirm = vm::confirmStep, correct = vm::correctStep, review = vm::reviewStep,
        addKey = { state.machine?.let { onAddKey(it.id) } }, clearError = vm::clearError,
    ))
}

/** The live view with pinch to zoom, then the trainer panel; stateless. */
@Composable
fun AgentContent(state: AgentUiState, actions: AgentActions) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        LiveView(state)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(if (state.streaming) tr("agents.screen.live") else tr("agents.screen.paused"), modifier = Modifier.weight(1f))
            Switch(state.streaming, actions.streaming, modifier = Modifier.testTag("streaming"))
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(tr("agents.screen.fps") + " " + tr("agents.screen.fpsValue", "fps" to state.fps))
            Slider(state.fps.toFloat(), { actions.fps(it.toInt()) }, valueRange = 1f..10f, steps = 8, modifier = Modifier.weight(1f).padding(start = 8.dp))
        }
        state.error?.let { e ->
            if (e is GxError.Refused) RefusalNotice(e, actions.addKey)
            else Text(errorText(e), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("agentError"))
            TextButton(onClick = actions.clearError) { Text(tr("common.dismiss")) }
        }
        HorizontalDivider()
        Text(tr("agents.trainer.title"), style = MaterialTheme.typography.titleMedium)
        state.question?.let { QuestionCard(it, actions) }
        state.attempt?.let { AttemptCard(it, actions) }
        if (state.attempt == null && state.question == null) Recording(state, actions)
    }
}

@Composable
private fun LiveView(state: AgentUiState) {
    var scale by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    val transform = rememberTransformableState { zoom, pan, _ ->
        scale = (scale * zoom).coerceIn(1f, 6f)
        offset = if (scale == 1f) Offset.Zero else offset + pan
    }
    Box(
        Modifier.fillMaxWidth().aspectRatio(16f / 10f).background(Color.Black).transformable(transform).testTag("agentLive"),
        contentAlignment = Alignment.Center,
    ) {
        val frame = state.frame
        if (frame != null) {
            Image(
                frame, tr("agents.screen.imageAlt"),
                Modifier.fillMaxSize().graphicsLayer(scaleX = scale, scaleY = scale, translationX = offset.x, translationY = offset.y),
                contentScale = ContentScale.Fit,
            )
        }
        when {
            state.starting -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                CircularProgressIndicator()
                Text(tr("agents.screen.starting"), color = Color.White)
            }
            state.problem != null -> Text(
                when (state.problem) {
                    CaptureProblem.EMPTY_FRAME -> tr("agents.screen.emptyFrame")
                    CaptureProblem.NOT_RUNNING -> tr("agents.screen.displayNotRunning")
                    CaptureProblem.FAILED -> tr("agents.screen.captureFailed", "status" to (state.problemStatus ?: 0))
                    CaptureProblem.CONNECTION_LOST -> tr("agents.screen.connectionLost")
                    CaptureProblem.START_FAILED -> state.startError ?: tr("agents.screen.startFailed")
                },
                color = Color.White, modifier = Modifier.background(Color(0x99000000)).padding(8.dp).testTag("agentProblem"),
            )
            frame == null && state.displayReady -> Text(tr("agents.screen.connecting"), color = Color.White)
        }
    }
}

@Composable
private fun QuestionCard(q: LearningEvent.Question, actions: AgentActions) {
    var text by remember(q.questionId) { mutableStateOf("") }
    Card(Modifier.fillMaxWidth().testTag("learningQuestion"), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            AssistChip(onClick = {}, label = {
                Text(when (q.questionType) {
                    "A" -> tr("agents.trainer.question.clarification")
                    "B" -> tr("agents.trainer.question.generalization")
                    "C" -> tr("agents.trainer.question.confirmation")
                    else -> tr("agents.trainer.question.generic")
                })
            })
            Text(q.text)
            val options = q.options
            if (options != null) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    options.forEach { o -> OutlinedButton(onClick = { actions.answer(o) }) { Text(o) } }
                }
            } else {
                OutlinedTextField(text, { text = it }, Modifier.fillMaxWidth(), placeholder = { Text(tr("agents.trainer.answerPlaceholder")) })
                Button(onClick = { actions.answer(text) }, enabled = text.isNotBlank()) { Text(tr("chat.input.send")) }
            }
            TextButton(onClick = { actions.answer("") }) { Text(tr("agents.trainer.skip")) }
        }
    }
}

@Composable
private fun AttemptCard(a: AttemptState, actions: AgentActions) {
    Card(Modifier.fillMaxWidth().testTag("attempt")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(a.demoName, style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                a.level?.let { AssistChip(onClick = {}, label = { Text(tr("agents.trainer.level.$it")) }) }
            }
            if (a.complete) {
                Text(if (a.success) tr("agents.trainer.success") else tr("agents.trainer.failed"),
                    color = if (a.success) Color(0xFF66BB6A) else MaterialTheme.colorScheme.error)
                Text(tr("agents.trainer.stepsCompleted", "completed" to a.stepsCompleted, "total" to a.totalSteps))
            } else {
                Text(tr("agents.trainer.stepOf", "step" to a.stepIndex + 1, "total" to a.totalSteps))
                LinearProgressIndicator({ if (a.totalSteps > 0) a.stepIndex.toFloat() / a.totalSteps else 0f }, Modifier.fillMaxWidth())
                if (a.stepDescription.isNotEmpty()) Text(a.stepDescription, style = MaterialTheme.typography.bodySmall)
                if (a.canConfirm) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        // The machine runs the step on Run this step; the other answer ends the replay there.
                        Button(onClick = actions.confirm, modifier = Modifier.testTag("stepConfirm")) { Text(stringResource(R.string.agent_step_run)) }
                        OutlinedButton(onClick = actions.correct, modifier = Modifier.testTag("stepCorrect")) { Text(stringResource(R.string.agent_step_stop)) }
                    }
                }
                a.review?.takeIf { a.canReview }?.let { r -> StepReviewPanel(r, actions) }
            }
        }
    }
}

/** TrainingFloater's "Did this step work?": the replay waits for this answer before the next step. */
@Composable
private fun StepReviewPanel(r: com.guaardvark.mobile.agent.LearningEvent.StepReview, actions: AgentActions) {
    Column(Modifier.fillMaxWidth().testTag("stepReview"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(tr("agents.trainer.didItWork"), style = MaterialTheme.typography.titleSmall)
        Text(
            if (r.machineSuccess) tr("agents.trainer.agentSawChange")
            else tr("agents.trainer.agentSawFailure", "error" to r.error.ifBlank { tr("agents.trainer.noReason") }),
            style = MaterialTheme.typography.bodySmall,
            color = if (r.machineSuccess) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error,
        )
        Text(tr("agents.trainer.doItYourself"), style = MaterialTheme.typography.bodySmall)
        if (r.nextDescription.isNotEmpty()) Text(tr("agents.trainer.nextStep", "step" to r.nextDescription), style = MaterialTheme.typography.bodySmall)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { actions.review("ok") }, modifier = Modifier.testTag("stepWorked")) { Text(tr("agents.trainer.worked")) }
            OutlinedButton(onClick = { actions.review("retry") }, modifier = Modifier.testTag("stepRetry")) { Text(tr("agents.trainer.retry")) }
            TextButton(onClick = { actions.review("stop") }, modifier = Modifier.testTag("stepStop")) { Text(tr("agents.trainer.stopAttempt")) }
        }
    }
}

@Composable
private fun Recording(state: AgentUiState, actions: AgentActions) {
    var name by remember { mutableStateOf("") }
    if (state.learning) {
        Text(tr("agents.trainer.recording"), color = MaterialTheme.colorScheme.error)
        Text(tr("agents.trainer.stepsCaptured", "count" to state.stepsRecorded))
        Button(onClick = actions.stopRecording) { Text(tr("agents.trainer.stopRecording")) }
        return
    }
    if (state.demos.isEmpty()) Text(tr("agents.trainer.noDemos"), style = MaterialTheme.typography.bodySmall)
    state.demos.forEach { d ->
        // The name takes the whole width; the two actions' labels are too long to share its row.
        Column(Modifier.fillMaxWidth()) {
            Text(d.name ?: d.description?.take(30) ?: tr("agents.trainer.untitled"))
            Text(listOfNotNull(d.autonomyLevel?.let { tr("agents.trainer.level.$it") }, tr("agents.trainer.attempts", "count" to d.attemptCount)).joinToString(" · "),
                style = MaterialTheme.typography.labelSmall)
            Row {
                TextButton(onClick = { actions.attempt(d) }) { Text(tr("agents.trainer.attemptDemo")) }
                TextButton(onClick = { actions.deleteDemo(d) }) { Text(tr("agents.trainer.deleteDemo")) }
            }
        }
    }
    OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), placeholder = { Text(tr("agents.trainer.demoName")) }, singleLine = true)
    Button(onClick = { actions.startRecording(name); name = "" }) { Text(tr("agents.trainer.startRecording")) }
}
