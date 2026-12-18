// frontend/src/api/chatService.js
// Version 3.0: Enhanced chat service with comprehensive input validation and security
import { BASE_URL, handleResponse } from "./apiClient";
import { validateChatInput, checkRateLimit, ValidationError } from "../utils/inputValidation";
import { RATE_LIMIT_MAX_REQUESTS, RATE_LIMIT_WINDOW_MS } from "../config/constants";
import { debugLog } from "../utils/debugLog";
import { translate } from "../i18n";

// The Code Editor's AI Assistant keeps its own chat session. Its prompts carry
// whole files, and without a session id the backend files them under its
// default session next to ordinary chat traffic. Alphanumeric only: that is
// what validateChatInput accepts for a session id.
export const CODE_EDITOR_SESSION_ID = "codeEditorAssistant";

// The system prompt for a request that asks for the saved rules to be left out.
const CODE_ONLY_PROMPT =
  "You are an expert code assistant. Analyze, generate, and improve code efficiently.\n" +
  "Focus on code quality, best practices, and practical solutions.\n" +
  "Provide concise, actionable code recommendations.";

/**
 * One chat turn on the engine the chat page uses, answered in the response
 * instead of over the socket (POST /chat/unified with wait). For a caller
 * that wants the reply as a value: the Code Editor assistant, and the chat
 * page while its socket is down. Resolves to { success, data: { response } }.
 */
const waitedTurn = async (sessionId, message, { useRag = true, projectId = null, systemPrompt = null, signal = null } = {}) => {
  const response = await fetch(`${BASE_URL}/chat/unified`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...(sessionId ? { session_id: sessionId } : {}),
      message,
      wait: true,
      ...(projectId ? { project_id: projectId } : {}),
      options: { use_rag: useRag, ...(systemPrompt ? { system_prompt: systemPrompt } : {}) },
    }),
    ...(signal ? { signal } : {}),
  });
  return handleResponse(response);
};

export const sendQuery = async (
  inputText,
  tags = [],
  projectId = null,
  sessionId = null,
  rulesCutoff = false
) => {
  try {
    // Rate limiting check
    const rateLimitId = `chat_${sessionId || 'anonymous'}_${Date.now().toString().slice(-6)}`;
    checkRateLimit(rateLimitId, RATE_LIMIT_MAX_REQUESTS, RATE_LIMIT_WINDOW_MS);

    // Skip security checks for code-related content (code editor prompts legitimately
    // contain patterns that look like XSS/SQL injection - onclick=, SELECT, etc.)
    const isCodeContent = tags && (
      tags.includes('coding') ||
      tags.includes('code') ||
      tags.includes('assistance') ||
      tags.some(tag => ['javascript', 'typescript', 'python', 'java', 'cpp', 'c', 'csharp', 'php', 'ruby', 'go', 'rust', 'swift', 'kotlin', 'scala', 'html', 'css', 'sql', 'json', 'xml', 'yaml'].includes(tag))
    );

    // Validate and sanitize input
    const validatedInput = validateChatInput({
      prompt: inputText,
      tags,
      project_id: projectId,
      session_id: sessionId
    }, { skipSecurityChecks: isCodeContent });

    const data = await waitedTurn(
      validatedInput.session_id || null,
      validatedInput.prompt,
      { projectId: validatedInput.project_id || null, systemPrompt: rulesCutoff ? CODE_ONLY_PROMPT : null }
    );

    if (typeof data === "object" && data !== null && data.error) {
      throw new Error(data.error);
    }

    return data;
  } catch (err) {
    console.error("chatService: Error sending query:", err.message);

    // Provide more specific error messages for validation errors
    if (err instanceof ValidationError) {
      return {
        error: err.message,
        validationErrors: err.errors || [err],
        code: err.code
      };
    }

    return { error: err.message || translate("messages.chat.sendQueryFailed") };
  }
};

export const sendCommandToQueryApi = async (
  commandText,
  sessionId = null,
  projectId = null
) => {
  debugLog("chatService: Sending command to /api/query", {
    commandLength: commandText?.length || 0,
    sessionId,
    projectId,
  });
  try {
    const payload = {
      prompt: commandText,
      session_id: sessionId,
      ...(projectId && { project_id: projectId }),
    };
    const response = await fetch(`${BASE_URL}/query`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await handleResponse(response);
    if (data && typeof data === "object" && data.error) {
      throw new Error(data.error.message || data.error);
    }
    return data;
  } catch (err) {
    console.error(
      "chatService: Error sending command to /api/query:",
      err.message,
      err.data || ""
    );
    throw new Error(err.message || translate("messages.chat.sendCommandFailed"));
  }
};

// Enhanced chat service with session context management
class EnhancedChatService {
  constructor() {
    this.sessionContexts = new Map(); // Local session context cache
    this.activeRequests = new Set(); // Track active requests to prevent duplicates
    this.requestResults = new Map(); // Cache recent results
  }

  /**
   * Send a message through enhanced chat with context management. The browser
   * never searches the web by itself; the backend searches when the turn needs it.
   */
  async sendEnhancedMessage(sessionId, message, options = {}) {
    const {
      useRag = true,
      projectId = null,
      rulesCutoff = false,
      requestId = `${sessionId}_${Date.now()}_${Math.random()}`,
      signal = null,
      onDeltaReceived = null,
    } = options;

    debugLog('chatService: sendEnhancedMessage called', {
      sessionId,
      requestId,
      messageLength: message?.length || 0,
    });

    // Check for duplicate requests
    const requestKey = `${sessionId}_${message}`;
    if (this.activeRequests.has(requestKey)) {
      debugLog('chatService: Duplicate request detected, blocking', { sessionId });
      throw new Error(translate("messages.chat.duplicateRequest"));
    }

    // Check for recent identical request
    if (this.requestResults.has(requestKey)) {
      const cachedResult = this.requestResults.get(requestKey);
      const timeDiff = Date.now() - cachedResult.timestamp;
      if (timeDiff < 2000) { // 2 second cache
        debugLog('chatService: Returning cached result for recent duplicate request');
        return { ...cachedResult.result, cached: true };
      }
    }

    // Mark request as active
    this.activeRequests.add(requestKey);
    debugLog('chatService: Marked request as active', { sessionId });

    try {
      let result = null;
      let enhancedSuccess = false;

      // The same turn the socket path starts, answered in the response.
      let turnError = null;
      try {
        debugLog('chatService: Sending a waited turn to the chat engine');
        const data = await waitedTurn(sessionId, message, {
          useRag,
          projectId,
          systemPrompt: rulesCutoff ? CODE_ONLY_PROMPT : null,
          signal,
        });

        if (data.success) {
          enhancedSuccess = true;
          debugLog('chatService: Enhanced chat API succeeded');
          
          // Store context locally for persistence
          this._updateSessionContext(sessionId, message, data.data.response);
          
          result = {
            success: true,
            content: data.data.response,
            userMessageId: data.data.user_message_id, // Pass through user message ID
            webSearchUsed: data.data.web_search_used === true,
            context_info: data.data.context_info,
            rag_info: data.data.rag_info,
            enhanced: true,
            requestId: requestId
          };

          // Notify delta callback with full response (non-streaming API)
          if (onDeltaReceived && data.data.response) {
            onDeltaReceived(data.data.response);
          }
        } else {
          debugLog('chatService: Enhanced chat API returned unsuccessful response');
        }
      } catch (enhancedError) {
        // A stopped or timed-out turn is over: sending the message again to the
        // basic route would post it twice, on a request nothing can stop.
        if (signal?.aborted || enhancedError?.name === 'AbortError') throw enhancedError;
        turnError = enhancedError;
      }

      // One engine answers. A failure is reported, not papered over with a
      // reply from a weaker path that knows no memories or tools.
      if (!enhancedSuccess) {
        throw turnError || new Error(translate("messages.chat.sendQueryFailed"));
      }

      // Cache the result
      this.requestResults.set(requestKey, {
        result: result,
        timestamp: Date.now()
      });

      // Clean up old cached results (keep only last 10)
      if (this.requestResults.size > 10) {
        const oldestKey = this.requestResults.keys().next().value;
        this.requestResults.delete(oldestKey);
      }

      debugLog('chatService: sendEnhancedMessage completed successfully', { 
        enhanced: result.enhanced, 
        fallback: result.fallback,
        requestId: requestId
      });

      return result;

    } catch (error) {
      console.error('chatService: Error in sendEnhancedMessage:', error);
      throw error;
    } finally {
      // Always remove from active requests
      this.activeRequests.delete(requestKey);
      debugLog('chatService: Removed request from active set', { sessionId });
    }
  }

  /**
   * Perform web search using backend API
   */
  async performWebSearch(query) {
    try {
      const response = await fetch(`${BASE_URL}/web-search/quick-search`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: query.substring(0, 200) }) // Limit query length
      });

      return await handleResponse(response);
    } catch (error) {
      console.error('Enhanced Chat: Web search error:', error);
      return { success: false, error: error.message };
    }
  }

  /**
   * Get enhanced chat history with context
   */
  async getEnhancedChatHistory(sessionId, limit = 50) {
    try {
      // Try to get enhanced context first
      const contextResponse = await fetch(`${BASE_URL}/enhanced-chat/${sessionId}/context`);
      let contextInfo = null;
      
      if (contextResponse.ok) {
        const contextData = await handleResponse(contextResponse);
        if (contextData.success) {
          contextInfo = contextData.data;
        }
      }

      // Get regular chat history
      const historyResponse = await fetch(`${BASE_URL}/enhanced-chat/${sessionId}/history?limit=${limit}`);
      const historyData = await handleResponse(historyResponse);

      // Combine with local context if available
      const localContext = this.sessionContexts.get(sessionId);

      return {
        messages: historyData.messages || [],
        context_info: contextInfo,
        local_context: localContext,
        enhanced: !!contextInfo
      };

    } catch (error) {
      console.error('Enhanced Chat: Error getting history:', error);
      // Fallback to basic history
      const response = await fetch(`${BASE_URL}/enhanced-chat/${sessionId}/history?limit=${limit}`);
      const data = await handleResponse(response);
      return {
        messages: data.messages || [],
        enhanced: false
      };
    }
  }

  /**
   * Clear enhanced session context
   */
  async clearEnhancedSession(sessionId) {
    try {
      // Clear backend context
      await fetch(`${BASE_URL}/enhanced-chat/${sessionId}/clear`, {
        method: "POST"
      });

      // Clear local context
      this.sessionContexts.delete(sessionId);

      return { success: true };
    } catch (error) {
      console.error('Enhanced Chat: Error clearing session:', error);
      return { success: false, error: error.message };
    }
  }

  /**
   * Update local session context
   */
  _updateSessionContext(sessionId, userMessage, assistantResponse) {
    if (!this.sessionContexts.has(sessionId)) {
      this.sessionContexts.set(sessionId, {
        messages: [],
        lastUpdate: Date.now()
      });
    }

    const context = this.sessionContexts.get(sessionId);
    context.messages.push(
      { role: 'user', content: userMessage, timestamp: Date.now() },
      { role: 'assistant', content: assistantResponse, timestamp: Date.now() }
    );

    // Keep only last 20 messages for memory efficiency
    if (context.messages.length > 20) {
      context.messages = context.messages.slice(-20);
    }

    context.lastUpdate = Date.now();
  }

  /**
   * Fallback to basic chat API
   */
  async _fallbackToBasicChat(sessionId, message, projectId, signal) {
    debugLog('chatService: Starting fallback to basic chat API', { sessionId, projectId });
    
    const debugId = `fallback-${Date.now()}`;
    const response = await fetch(`${BASE_URL}/simple-chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({
        message: message,
        session_id: sessionId,
        project_id: projectId,
        debug_id: debugId
      }),
      ...(signal ? { signal } : {}),
    });

    if (!response.ok) {
      console.error('chatService: Basic chat API error:', response.status, response.statusText);
      throw new Error(translate("messages.chat.apiError", { status: response.status }));
    }

    debugLog('chatService: Basic chat API response received, processing stream');

    // Handle streaming response
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let content = '';
    let chunkCount = 0;

    // eslint-disable-next-line no-constant-condition
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        debugLog('chatService: Stream completed', { chunkCount });
        break;
      }

      chunkCount++;
      const chunk = decoder.decode(value);
      const lines = chunk.split('\n');

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const data = JSON.parse(line.substring(6));
            if (data.delta) {
              content += data.delta;
            }
          } catch (e) {
            debugLog('chatService: Failed to parse streaming data', {
              lineLength: line.length,
            });
          }
        }
      }
    }

    debugLog('chatService: Fallback chat completed', { 
      contentLength: content.length,
      debugId: debugId
    });

    // Update local context
    this._updateSessionContext(sessionId, message, content);

    return {
      success: true,
      content: content,
      enhanced: false,
      fallback: true
    };
  }
}

// Create singleton instance
const enhancedChatService = new EnhancedChatService();

export const sendChatMessage = async (
  sessionId,
  userMessage,
  projectId = null,
  onDeltaReceived,
  onRagDebugReceived,
  signal = null,
  _chatMode = null,
  rulesCutoff = false
) => {
  debugLog('chatService: sendChatMessage called', {
    sessionId,
    userMessageLength: typeof userMessage === 'string' ? userMessage.length : 0,
    projectId,
    rulesCutoff
  });
  
  // Track this request to prevent duplicate processing
  const requestId = `${sessionId}_${Date.now()}_${Math.random()}`;
  debugLog('chatService: Request ID', requestId);
  
  // Use enhanced chat service for better features
  const result = await enhancedChatService.sendEnhancedMessage(sessionId, userMessage, {
    useRag: true,
    debugMode: false,
    projectId: projectId,
    requestId: requestId,
    rulesCutoff: rulesCutoff,
    signal: signal,
    onDeltaReceived: onDeltaReceived,
  });

  debugLog('chatService: sendChatMessage result', {
    success: result.success,
    enhanced: result.enhanced,
    fallback: result.fallback,
    requestId: requestId
  });

  return result;
};

// Export additional enhanced chat functions
export const getEnhancedChatHistory = async (sessionId, limit = 50) => {
  return await enhancedChatService.getEnhancedChatHistory(sessionId, limit);
};

export const clearEnhancedSession = async (sessionId) => {
  return await enhancedChatService.clearEnhancedSession(sessionId);
};

export const performWebSearch = async (query) => {
  return await enhancedChatService.performWebSearch(query);
};

// Context Management Functions
export const getContextStats = async (sessionId) => {
  try {
    const response = await fetch(`${BASE_URL}/enhanced-chat/${sessionId}/context`);
    const data = await handleResponse(response);
    return data.success ? data.data : null;
  } catch (error) {
    console.error('Error getting context stats:', error);
    return null;
  }
};

export const clearSessionContext = async (sessionId) => {
  try {
    const response = await fetch(`${BASE_URL}/enhanced-chat/${sessionId}/clear`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' }
    });
    return await handleResponse(response);
  } catch (error) {
    console.error('Error clearing session context:', error);
    throw error;
  }
};

export const getSystemHealth = async () => {
  try {
    const response = await fetch(`${BASE_URL}/rag-debug/system-health`);
    const data = await handleResponse(response);
    return data.success ? data.data : null;
  } catch (error) {
    console.error('Error getting system health:', error);
    return null;
  }
};

export const getChatHistory = async (
  sessionId,
  beforeId = null,
  limit = 50
) => {
  try {
    const params = new URLSearchParams();
    if (beforeId) params.append("before_id", beforeId);
    params.append("limit", limit.toString());
    const url = `${BASE_URL}/enhanced-chat/${sessionId}/history?${params.toString()}`;
    debugLog("chatService: getChatHistory request", { sessionId, beforeId, limit });
    const response = await fetch(url);
    const raw = await handleResponse(response);
    let data = raw;
    if (raw && typeof raw === "object" && raw.data) {
      data = raw.data;
    }
    if (
      typeof data === "object" &&
      data !== null &&
      Array.isArray(data.messages)
    ) {
      debugLog("chatService: getChatHistory returning messages", {
        count: data.messages.length,
      });
      return data;
    }
    console.warn(
      `chatService: getChatHistory unexpected data for ${sessionId}:`,
      raw
    );
    return { messages: [], has_more: false };
  } catch (err) {
    console.error(
      `chatService: Error fetching chat history for ${sessionId}:`,
      err.message
    );
    throw err;
  }
};

export const listChatSessions = async (projectId, limit = 50, offset = 0) => {
  try {
    const params = new URLSearchParams();
    if (projectId != null) params.append("project_id", projectId);
    params.append("limit", limit.toString());
    params.append("offset", offset.toString());
    const response = await fetch(`${BASE_URL}/enhanced-chat/sessions?${params.toString()}`);
    const data = await handleResponse(response);
    return data;
  } catch (err) {
    console.error("chatService: Error listing chat sessions:", err.message);
    throw err;
  }
};

export const deleteChatSession = async (sessionId) => {
  const response = await fetch(`${BASE_URL}/enhanced-chat/sessions/${sessionId}`, {
    method: "DELETE",
  });
  return handleResponse(response);
};

/**
 * Export every stored chat session to a timestamped folder under data/outputs.
 * Resolves to `{ success, directory, relative_directory, sessions, messages, exported_at }`.
 */
export const exportChatSessions = async () => {
  const response = await fetch(`${BASE_URL}/chat-sessions/export`, { method: "POST" });
  const data = await handleResponse(response);
  if (!data || data.success === false) {
    throw new Error((data && data.error) || translate("messages.chat.exportFailed"));
  }
  return data;
};
