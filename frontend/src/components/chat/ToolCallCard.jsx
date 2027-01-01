/**
 * ToolCallCard - Inline collapsible step for a single tool call + result:
 * a title coloured by the call's state over plain text. Displayed within a
 * message bubble during unified chat streaming.
 */
import React, { useEffect, useState } from "react";
import PropTypes from "prop-types";
import {
  Box,
  Typography,
  Collapse,
  IconButton,
  CircularProgress,
} from "@mui/material";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import ExpandLessIcon from "@mui/icons-material/ExpandLess";
import ThumbUpIcon from "@mui/icons-material/ThumbUp";
import ThumbDownIcon from "@mui/icons-material/ThumbDown";
import ThumbUpOutlinedIcon from "@mui/icons-material/ThumbUpOutlined";
import ThumbDownOutlinedIcon from "@mui/icons-material/ThumbDownOutlined";
import SecurityIcon from "@mui/icons-material/Security";
import Tooltip from "@mui/material/Tooltip";
import CodeHighlighter from "../common/CodeHighlighter";
import { AUTH_REFUSED_EVENT } from "../../api/apiAuth";
import { BASE_URL } from "../../api/apiClient";
import { APPROVAL_EVENT } from "../../api/unifiedChatService";
import { ActionButton } from "../settings/ui";
import { guardedMediaSrc } from "../../utils/assetGuard";
import ArtifactCard, { CSVTable, artifactShape } from "./ArtifactCard";
import SelfEditNotice from "./SelfEditNotice";
import VarkVidPlanCard from "./VarkVidPlanCard";
import AgentUndoNotice from "./AgentUndoNotice";
import { consentImageSrc } from "./consentApproval";
import { translate, useUiTranslation } from "../../i18n";
import { STEP_COLORS, stepHeaderSx, stepTitleSx, stepBodySx } from "./stepText";

// Tools that get thumbs up/down feedback — agent actions the user can judge
const FEEDBACK_TOOLS = new Set(["agent_task_execute", "agent_screen_capture"]);

const consentCopy = () => translate("chat.toolCall.consentCopy");

const ToolCallCard = ({
  toolName,
  params,
  result,
  durationMs,
  isPending,
  sessionId,
  outputChunks,
  requiresApproval,
  onApproval,
  consent,
  consentImage,
  consentPrompt,
  approvalReason,
  approvalOnceOnly,
  messageId,
  requestId,
  cardKey,
}) => {
  const { t } = useUiTranslation();
  const artifact = result?.artifact || null;
  const varkvid = result?.card?.kind === "varkvid" ? result.card : null;
  // A card that produced a file, or has a plan to check, opens by default so it is visible in the thread.
  const [expanded, setExpanded] = useState(Boolean(artifact || varkvid));
  const [feedback, setFeedback] = useState(null); // null | "up" | "down"
  const [taughtNote, setTaughtNote] = useState("");
  const [responded, setResponded] = useState(false);

  // Keyed on identity, not the object, so a parent that rebuilds `result` each
  // render cannot re-open a card the user has collapsed.
  const artifactKey = artifact ? `${artifact.filename}:${artifact.size_bytes}` : null;
  useEffect(() => {
    if (artifactKey) setExpanded(true);
  }, [artifactKey]);
  const varkvidKey = varkvid?.job_id || null;
  useEffect(() => {
    if (varkvidKey) setExpanded(true);
  }, [varkvidKey]);

  const showFeedback = FEEDBACK_TOOLS.has(toolName) && result && !isPending;

  // scope "always": run this tool without a card from now on (withdrawn on
  // the Agent Tools page). Plain Approve covers this call only.
  // A yes this device may not give leaves the card waiting: show its buttons again.
  useEffect(() => {
    if (!responded || !isPending) return undefined;
    const onRefused = (event) => {
      if (event.detail?.url === APPROVAL_EVENT) setResponded(false);
    };
    window.addEventListener(AUTH_REFUSED_EVENT, onRefused);
    return () => window.removeEventListener(AUTH_REFUSED_EVENT, onRefused);
  }, [responded, isPending]);

  const handleApproval = (approved, scope) => {
    setResponded(true);
    if (onApproval) {
      if (scope) onApproval(approved, scope);
      else onApproval(approved);
    }
  };

  const handleFeedback = async (positive) => {
    const newFeedback = positive ? "up" : "down";
    // Clicking the lit thumb withdraws the verdict; the backend reverses
    // what it taught.
    const verdict = feedback === newFeedback ? "none" : newFeedback;
    const previous = feedback;
    setFeedback(verdict === "none" ? null : verdict);
    try {
      const res = await fetch(`${BASE_URL}/agent-control/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          verdict,
          kind: `tool:${toolName}@${cardKey ?? "0.0"}`,
          type: "tool_action",
          message_id: messageId ?? null,
          request_id: requestId ?? null,
          tool_name: toolName,
          task: params?.task || toolName,
          session_id: sessionId || null,
          steps: result?.metadata?.steps || null,
          time_seconds: result?.metadata?.time_seconds || (durationMs ? durationMs / 1000 : null),
          model: "",
          why_text: null,
          why_tags: [],
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data?.success === false) throw new Error(data?.error || `HTTP ${res.status}`);
      const labels = (data?.taught || []).map((t) => t?.label).filter(Boolean);
      setTaughtNote(labels.join(" · "));
      if (labels.length) setTimeout(() => setTaughtNote(""), 5000);
    } catch (err) {
      console.error("Feedback submit failed:", err);
      setFeedback(previous);
    }
  };

  const isSuccess = result?.success;
  const isError = result && !result.success;
  // Waiting states (approval, running) use the theme's primary colour; red and
  // green are kept for a tool that actually failed or finished.
  const awaitingApproval = requiresApproval && !responded;
  const titleColor = awaitingApproval || isPending
    ? STEP_COLORS.toolPending
    : isSuccess
    ? STEP_COLORS.toolSuccess
    : isError
    ? STEP_COLORS.toolError
    : STEP_COLORS.toolIdle;

  // Summarize params for collapsed view
  const paramSummary = params
    ? Object.entries(params)
        .map(([k, v]) => {
          const val = typeof v === "string" ? v : JSON.stringify(v);
          return `${k}=${val.length > 30 ? val.slice(0, 30) + "..." : val}`;
        })
        .join(", ")
    : "";

  return (
    <Box sx={{ my: 0.5 }}>
      {/* Collapsed header */}
      <Box
        sx={{ ...stepHeaderSx, color: titleColor }}
        onClick={() => setExpanded((prev) => !prev)}
      >
        {awaitingApproval ? (
          <SecurityIcon sx={{ fontSize: 14 }} />
        ) : isPending ? (
          <CircularProgress size={12} color="inherit" />
        ) : null}

        <Typography component="span" sx={{ ...stepTitleSx, flexShrink: 0 }}>
          {toolName} {awaitingApproval && t("chat.toolCall.needsApproval")}
        </Typography>

        {paramSummary && (
          <Typography
            component="span"
            sx={{
              color: "text.secondary",
              minWidth: 0,
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
              fontSize: "0.75rem",
            }}
          >
            ({paramSummary})
          </Typography>
        )}

        {durationMs != null && (
          <Typography component="span" sx={{ color: "text.secondary", fontSize: "0.75rem", flexShrink: 0 }}>
            {durationMs}ms
          </Typography>
        )}

        <IconButton
          size="small"
          disableRipple
          sx={{ p: 0, color: "inherit", "&:hover": { bgcolor: "transparent" } }}
        >
          {expanded ? (
            <ExpandLessIcon sx={{ fontSize: 16 }} />
          ) : (
            <ExpandMoreIcon sx={{ fontSize: 16 }} />
          )}
        </IconButton>
      </Box>

      {/* Expanded details */}
      <Collapse in={expanded || (requiresApproval && !responded)}>
        <Box sx={{ pb: 0.5, fontSize: "0.75rem" }}>
          {/* Approval UI */}
          {requiresApproval && !responded && (
            consent ? (
              <Box
                data-testid="consent-approval-card"
                sx={{ mb: 1, p: 1.25, bgcolor: "background.paper", borderRadius: 1, border: "1px solid", borderColor: "divider" }}
              >
                <Typography variant="body2" sx={{ display: "block", mb: 1, lineHeight: 1.45 }}>
                  {consentCopy()}
                </Typography>
                {(consentImage || consentPrompt) && (
                  <Box sx={{ display: "flex", gap: 1, alignItems: "flex-start", mb: 1 }}>
                    {consentImageSrc(consentImage) && (
                      <Box
                        component="img"
                        src={guardedMediaSrc(consentImageSrc(consentImage))}
                        alt={t("chat.toolCall.referenceAlt")}
                        sx={{
                          width: 72,
                          height: 72,
                          objectFit: "cover",
                          borderRadius: 1,
                          border: "1px solid",
                          borderColor: "divider",
                          flexShrink: 0,
                        }}
                      />
                    )}
                    <Box sx={{ minWidth: 0 }}>
                      {consentPrompt && (
                        <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                          {consentPrompt}
                        </Typography>
                      )}
                      {consentImage && !consentImageSrc(consentImage) && (
                        <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.25 }}>
                          {t("chat.toolCall.reference", { image: consentImage })}
                        </Typography>
                      )}
                    </Box>
                  </Box>
                )}
                <Box sx={{ display: "flex", gap: 1, alignItems: "center", flexWrap: "wrap" }}>
                  <ActionButton kind="primary" onClick={() => handleApproval(true)}>
                    {t("chat.toolCall.consentApprove")}
                  </ActionButton>
                  <ActionButton kind="link" onClick={() => handleApproval(false)}>
                    {t("chat.toolCall.decline")}
                  </ActionButton>
                </Box>
              </Box>
            ) : (
              <Box
                data-testid="tool-approval-card"
                sx={{ mb: 1, p: 1.25, bgcolor: "background.paper", borderRadius: 1, border: "1px solid", borderColor: "divider" }}
              >
                {approvalReason && (
                  <Typography
                    variant="body2"
                    data-testid="tool-approval-reason"
                    sx={{ display: "block", mb: 0.75, whiteSpace: "pre-wrap" }}
                  >
                    {approvalReason}
                  </Typography>
                )}
                <Typography variant="body2" sx={{ display: "block", mb: 1 }}>
                  {t("chat.toolCall.approvalPrompt")}
                </Typography>
                <Box sx={{ display: "flex", gap: 1, alignItems: "center", flexWrap: "wrap" }}>
                  <ActionButton kind="primary" onClick={() => handleApproval(true)}>
                    {t("chat.toolCall.approve")}
                  </ActionButton>
                  {!approvalOnceOnly && (
                    <ActionButton
                      kind="neutral"
                      tooltip={t("chat.toolCall.alwaysApproveTooltip", { tool: toolName })}
                      onClick={() => handleApproval(true, "always")}
                    >
                      {t("chat.toolCall.alwaysApprove")}
                    </ActionButton>
                  )}
                  <ActionButton kind="link" onClick={() => handleApproval(false)}>
                    {t("chat.toolCall.reject")}
                  </ActionButton>
                </Box>
              </Box>
            )
          )}

          {/* Parameters */}
          {params && Object.keys(params).length > 0 && (
            <Box sx={{ mb: 0.5 }}>
              <Typography
                component="div"
                sx={{ color: "text.secondary", fontWeight: 600, fontSize: "0.75rem" }}
              >
                {t("chat.toolCall.parameters")}:
              </Typography>
              <Box
                component="pre"
                sx={{ ...stepBodySx, fontFamily: "monospace", overflow: "auto", maxHeight: 120 }}
              >
                {JSON.stringify(params, null, 2)}
              </Box>
            </Box>
          )}

          {/* Streaming/Final Result */}
          {(outputChunks || result) && !artifact && (
            <Box>
              <Typography
                component="div"
                sx={{ color: "text.secondary", fontWeight: 600, fontSize: "0.75rem" }}
              >
                {isPending ? t("chat.toolCall.outputStreaming") : t("chat.toolCall.result")}:
              </Typography>
              
              {/* Specialized Renderers */}
              {toolName.includes("execute_python") && (result?.output || outputChunks) ? (
                <CodeHighlighter
                  language="python"
                  customStyle={{ fontSize: "0.6rem", margin: 0, borderRadius: 4 }}
                >
                  {result?.output || outputChunks}
                </CodeHighlighter>
              ) : toolName.includes("csv") && result?.output ? (
                <CSVTable csvString={result.output} />
              ) : (
                <Box
                  component="pre"
                  sx={{
                    ...stepBodySx,
                    fontFamily: "monospace",
                    color: isError ? "error.main" : "text.primary",
                    overflow: "auto",
                    maxHeight: 200,
                  }}
                >
                  {isPending 
                    ? (outputChunks || t("chat.toolCall.waitingForOutput"))
                    : isSuccess
                    ? result.output || t("chat.toolCall.successNoOutput")
                    : result.error || t("chat.toolCall.unknownError")}
                </Box>
              )}
            </Box>
          )}

          {artifact && <ArtifactCard artifact={artifact} />}

          {varkvid && <VarkVidPlanCard card={varkvid} />}

          {result?.self_edit && <SelfEditNotice edit={result.self_edit} />}

          {/* What was checked after the call, and the files it changed */}
          {result?.verification?.summary && (
            <Typography
              variant="caption"
              data-testid="tool-outcome-check"
              sx={{
                display: "block",
                mt: 0.5,
                wordBreak: "break-word",
                color: result.verification.ok === false ? "error.main" : "text.secondary",
              }}
            >
              {result.verification.summary}
            </Typography>
          )}
          {result?.undo && <AgentUndoNotice undo={result.undo} />}

          {/* Thumbs up/down feedback for agent tasks */}
          {showFeedback && (
            <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, mt: 0.5, justifyContent: "flex-end" }}>
              <Typography variant="caption" sx={{ color: "text.secondary", mr: 0.5 }}>
                {t("chat.toolCall.feedbackPrompt")}
              </Typography>
              <Tooltip title={t("chat.toolCall.feedbackUp")}>
                <IconButton
                  size="small"
                  onClick={() => handleFeedback(true)}
                  sx={{ p: 0.25 }}
                >
                  {feedback === "up" ? (
                    <ThumbUpIcon sx={{ fontSize: 16, color: "success.main" }} />
                  ) : (
                    <ThumbUpOutlinedIcon sx={{ fontSize: 16, opacity: 0.5 }} />
                  )}
                </IconButton>
              </Tooltip>
              <Tooltip title={t("chat.toolCall.feedbackDown")}>
                <IconButton
                  size="small"
                  onClick={() => handleFeedback(false)}
                  sx={{ p: 0.25 }}
                >
                  {feedback === "down" ? (
                    <ThumbDownIcon sx={{ fontSize: 16, color: "error.main" }} />
                  ) : (
                    <ThumbDownOutlinedIcon sx={{ fontSize: 16, opacity: 0.5 }} />
                  )}
                </IconButton>
              </Tooltip>
            </Box>
          )}
          {showFeedback && taughtNote && (
            <Typography variant="caption" sx={{ display: "block", textAlign: "right", fontSize: "0.65rem", color: "text.secondary" }}>
              {taughtNote}
            </Typography>
          )}
        </Box>
      </Collapse>
    </Box>
  );
};

ToolCallCard.propTypes = {
  toolName: PropTypes.string.isRequired,
  params: PropTypes.object,
  result: PropTypes.shape({
    success: PropTypes.bool,
    output: PropTypes.string,
    error: PropTypes.string,
    artifact: artifactShape,
    verification: PropTypes.shape({ ok: PropTypes.bool, summary: PropTypes.string }),
    undo: PropTypes.object,
    card: PropTypes.object,
  }),
  durationMs: PropTypes.number,
  isPending: PropTypes.bool,
  sessionId: PropTypes.string,
  // The reply this card belongs to, so a thumb names the row.
  messageId: PropTypes.number,
  requestId: PropTypes.string,
  cardKey: PropTypes.string,
  outputChunks: PropTypes.string,
  requiresApproval: PropTypes.bool,
  onApproval: PropTypes.func,
  consent: PropTypes.bool,
  consentImage: PropTypes.string,
  consentPrompt: PropTypes.string,
  approvalReason: PropTypes.string,
  approvalOnceOnly: PropTypes.bool,
};

export default ToolCallCard;
