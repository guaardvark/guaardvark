package com.guaardvark.mobile.agent

import com.guaardvark.mobile.net.GxJson
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import org.json.JSONObject

/**
 * The teach-by-demonstration events (backend/socketio_events.py emit_* helpers)
 * as components/agent/TrainingFloater.jsx reads them.
 */
sealed interface LearningEvent {
    data class Started(val demonstrationId: Int?) : LearningEvent
    data class Stopped(val stepCount: Int) : LearningEvent
    data class Question(val questionId: JsonElement, val questionType: String?, val text: String, val options: List<String>?) : LearningEvent
    data class StepPreview(val stepIndex: Int, val actionType: String?, val targetDescription: String?, val confidence: Double?) : LearningEvent
    data class StepExecuted(val stepIndex: Int) : LearningEvent
    /**
     * A guided step has run and the replay waits (backend SIGNOFF_TIMEOUT, 300 s) for a
     * person's verdict: agent:step_confirm with "ok" or "retry", or agent:step_correct to stop.
     */
    data class StepReview(
        val stepIndex: Int,
        val actionType: String?,
        val targetDescription: String?,
        val machineSuccess: Boolean,
        val error: String,
        val nextDescription: String,
    ) : LearningEvent
    data class StepSigned(val stepIndex: Int) : LearningEvent
    data class AttemptComplete(val success: Boolean, val stepsCompleted: Int) : LearningEvent

    companion object {
        val NAMES = listOf(
            "agent:learning_mode_started", "agent:learning_mode_stopped", "agent:learning_question",
            "agent:step_preview", "agent:step_executed", "agent:attempt_complete",
            "agent:step_review", "agent:step_signed",
        )

        fun parse(name: String, json: String): LearningEvent? = runCatching {
            val o = GxJson.parseToJsonElement(json) as? JsonObject ?: return null
            fun s(k: String) = (o[k] as? JsonPrimitive)?.contentOrNull
            fun i(k: String) = (o[k] as? JsonPrimitive)?.intOrNull
            when (name) {
                "agent:learning_mode_started" -> Started(i("demonstration_id"))
                "agent:learning_mode_stopped" -> Stopped(i("step_count") ?: 0)
                "agent:learning_question" -> Question(
                    o["question_id"] ?: return null, s("question_type"), s("text") ?: "",
                    (o["options"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull },
                )
                "agent:step_preview" -> StepPreview(i("step_index") ?: 0, s("action_type"), s("target_description"), (o["confidence"] as? JsonPrimitive)?.doubleOrNull)
                "agent:step_executed" -> StepExecuted(i("step_index") ?: 0)
                "agent:step_review" -> StepReview(
                    i("step_index") ?: return null, s("action_type"), s("target_description"),
                    (o["machine_success"] as? JsonPrimitive)?.booleanOrNull == true,
                    s("error").orEmpty(), s("next_description").orEmpty(),
                )
                "agent:step_signed" -> StepSigned(i("step_index") ?: 0)
                "agent:attempt_complete" -> AttemptComplete((o["success"] as? JsonPrimitive)?.booleanOrNull == true, i("steps_completed") ?: 0)
                else -> null
            }
        }.getOrNull()
    }
}

/** An attempt at a demonstration, as TrainingFloater's attemptInfo. */
data class AttemptState(
    val demoName: String,
    val level: String?,
    val totalSteps: Int,
    val stepIndex: Int = 0,
    val stepDescription: String = "",
    val confidence: Double? = null,
    val awaitingConfirm: Boolean = false,
    val complete: Boolean = false,
    val success: Boolean = false,
    val stepsCompleted: Int = 0,
    /** The step that ran and waits for a verdict, as TrainingFloater's "Did this step work?". */
    val review: LearningEvent.StepReview? = null,
) {
    /** TrainingFloater shows Confirm / Correct only on a guided attempt's step preview. */
    val canConfirm: Boolean get() = awaitingConfirm && level == "guided" && !complete

    val canReview: Boolean get() = review != null && !complete
}

fun reduceAttempt(a: AttemptState, e: LearningEvent): AttemptState = when (e) {
    is LearningEvent.StepPreview -> a.copy(
        stepIndex = e.stepIndex, stepDescription = "${e.actionType}: ${e.targetDescription}",
        confidence = e.confidence, awaitingConfirm = true, review = null,
    )
    is LearningEvent.StepReview -> a.copy(
        // emit_step_review sends no action_type.
        stepIndex = e.stepIndex, stepDescription = listOfNotNull(e.actionType, e.targetDescription).joinToString(": "),
        awaitingConfirm = false, review = e,
    )
    is LearningEvent.StepSigned -> a.copy(review = null)
    is LearningEvent.StepExecuted -> a.copy(stepIndex = e.stepIndex + 1, awaitingConfirm = false, review = null)
    is LearningEvent.AttemptComplete -> a.copy(complete = true, success = e.success, stepsCompleted = e.stepsCompleted, review = null)
    else -> a
}

/** agent:step_confirm, as TrainingFloater sends it. */
fun stepConfirm(stepIndex: Int): JSONObject = JSONObject().put("step_index", stepIndex)

/**
 * agent:step_confirm with a verdict on a step that ran: "ok" or "retry". The replay ignores
 * a reply that names another step. Stopping goes as agent:step_correct, which a paired phone
 * may send without "Allow running code".
 */
fun stepVerdict(stepIndex: Int, verdict: String): JSONObject {
    require(verdict == "ok" || verdict == "retry") { "verdict must be ok or retry" }
    return JSONObject().put("step_index", stepIndex).put("verdict", verdict)
}

/** agent:step_correct: TrainingFloater sends an empty correction. */
fun stepCorrect(stepIndex: Int): JSONObject = JSONObject().put("step_index", stepIndex).put("correction", JSONObject())

/** agent:learning_answer; question_id is passed back as the server sent it. */
fun learningAnswer(questionId: JsonElement, answer: String): JSONObject =
    JSONObject().put("question_id", (questionId as? JsonPrimitive)?.let { p -> p.intOrNull ?: p.contentOrNull } ?: questionId.toString())
        .put("answer", answer)
