package com.guaardvark.mobile.chat

/**
 * Event payloads copied from the emit calls that produce them. Values are
 * made up; keys and shapes are the backend's.
 */
enum class EventFixture(val event: String, val file: String, val source: String) {
    JOINED("chat:joined", "chat_joined.json", "backend/socketio_events.py:handle_chat_join"),
    THINKING("chat:thinking", "chat_thinking.json", "backend/services/unified_chat_engine.py:_run_chat (emit_fn chat:thinking)"),
    THINKING_AGENT("chat:thinking", "chat_thinking_agent.json", "backend/services/agent_executor.py:execute (_live_emit chat:thinking, source agent_loop)"),
    REASONING_DELTA("chat:reasoning", "chat_reasoning_delta.json", "backend/services/unified_chat_engine.py (emit_fn chat:reasoning delta)"),
    REASONING_DONE("chat:reasoning", "chat_reasoning_done.json", "backend/services/unified_chat_engine.py (emit_fn chat:reasoning done/text)"),
    TOKEN("chat:token", "chat_token.json", "backend/services/unified_chat_engine.py (emit_fn chat:token)"),
    TOKEN_2("chat:token", "chat_token_2.json", "backend/services/unified_chat_engine.py (emit_fn chat:token)"),
    TOKEN_RESET("chat:token", "chat_token_reset.json", "backend/services/unified_chat_engine.py (emit_fn chat:token reset)"),
    TOOL_CALL("chat:tool_call", "chat_tool_call.json", "backend/services/unified_chat_engine.py (emit_fn chat:tool_call)"),
    TOOL_CALL_PYTHON("chat:tool_call", "chat_tool_call_python.json", "backend/services/unified_chat_engine.py (emit_fn chat:tool_call)"),
    TOOL_RESULT("chat:tool_result", "chat_tool_result.json", "backend/services/unified_chat_engine.py (emit_fn chat:tool_result result_payload)"),
    TOOL_OUTPUT_CHUNK("chat:tool_output_chunk", "chat_tool_output_chunk.json", "backend/services/unified_chat_engine.py (emit_fn chat:tool_output_chunk)"),
    APPROVAL("chat:tool_approval_request", "chat_tool_approval_request.json", "backend/services/unified_chat_engine.py:UnifiedChatEngine._await_tool_approval"),
    APPROVAL_WARNING("chat:tool_approval_request", "chat_tool_approval_request_warning.json", "unified_chat_engine.py:_approval_detail (always_ask_reason warning)"),
    APPROVAL_CONSENT("chat:tool_approval_request", "chat_tool_approval_request_consent.json", "unified_chat_engine.py:_approval_detail (consent_gate)"),
    APPROVAL_IGNORED("chat:tool_approval_ignored", "chat_tool_approval_ignored.json", "backend/socketio_events.py:handle_tool_approval_response"),
    IMAGE_SCREENSHOT("chat:image", "chat_image_screenshot.json", "backend/services/agent_brain.py (emit_fn chat:image, screenshot_url)"),
    VIDEO("chat:video", "chat_video.json", "backend/services/unified_chat_engine.py (emit_fn chat:video)"),
    AUDIO("chat:audio", "chat_audio.json", "backend/services/unified_chat_engine.py (emit_fn chat:audio)"),
    COMPLETE("chat:complete", "chat_complete.json", "backend/services/unified_chat_engine.py :UnifiedChatEngine._run_chat (emit_fn chat:complete)"),
    COMPLETE_SELF("chat:complete", "chat_complete_self_analysis.json", "unified_chat_engine.py (complete_extra self_analysis)"),
    COMPLETE_PLAN("chat:complete", "chat_complete_plan.json", "backend/services/plan_mode.py (emit_fn chat:complete with plan)"),
    PLAN_UPDATE("chat:plan_update", "chat_plan_update.json", "backend/services/plan_executor.py (emit_fn chat:plan_update)"),
    PLAN_STEP("chat:plan_step", "chat_plan_step.json", "backend/services/plan_executor.py (emit_fn chat:plan_step)"),
    PLAN_STEP_DONE("chat:plan_step_done", "chat_plan_step_done.json", "backend/services/plan_executor.py:__call__ (chat:plan_step_done)"),
    PLAN_MODE("chat:plan_mode", "chat_plan_mode.json", "backend/api/chat_plans_api.py:_emit_mode"),
    ERROR("chat:error", "chat_error.json", "backend/services/unified_chat_engine.py (emit_fn chat:error)"),
    ERROR_ATTACHMENT("chat:error", "chat_error_attachment.json", "backend/socketio_events.py:handle_chat_send (attachment_too_large)"),
    ABORTED("chat:aborted", "chat_aborted.json", "backend/socketio_events.py:handle_chat_abort"),
    MESSAGE_SAVED("chat:message_saved", "chat_message_saved.json", "backend/services/unified_chat_engine.py:emit_message_saved"),
    ;

    val json: String get() = EventFixture::class.java.getResource("/fixtures/events/$file")!!.readText()
    fun parsed(): ChatEvent = ChatEvent.parse(event, json) ?: error("$file ($source) did not parse")
}
