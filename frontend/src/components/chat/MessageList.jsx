// frontend/src/components/chat/MessageList.jsx
// Version 1.0: Renders a list of messages and handles auto-scrolling.
import React, { useRef, useEffect, useImperativeHandle, forwardRef } from "react";
import PropTypes from "prop-types";
import { Box } from "@mui/material";
import MessageItem from "./MessageItem";

const MessageList = forwardRef(({ messages, sessionId, onOrchestratorUpdate, focusMessageId = null, onFocused }, ref) => {
  const scrollRef = useRef(null);
  const safeMessages = Array.isArray(messages) ? messages : [];

  const scrollToBottom = () => {
    if (scrollRef.current) {
      requestAnimationFrame(() => {
        if (scrollRef.current) {
          scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
        }
      });
    }
  };

  // A link to one reply opens the chat there instead of at its end, and marks
  // it briefly. The reply stays in view until a message is added.
  const focusedRef = useRef(null);
  useEffect(() => {
    const target = focusMessageId == null ? null
      : scrollRef.current?.querySelector(`[data-message-id="${focusMessageId}"]`)?.firstElementChild;
    if (target) {
      focusedRef.current = safeMessages.length;
      // Only the list moves: scrollIntoView would also scroll the page around it.
      const list = scrollRef.current;
      list.scrollTo?.({
        top: list.scrollTop + target.getBoundingClientRect().top - list.getBoundingClientRect().top - 16,
        behavior: "instant",
      });
      target.animate?.([{ outline: "2px solid currentColor", outlineOffset: "4px" }, { outline: "2px solid transparent", outlineOffset: "4px" }], { duration: 2500 });
      onFocused?.();
      return;
    }
    if (focusedRef.current === safeMessages.length) return;
    focusedRef.current = null;
    scrollToBottom();
  }, [messages, focusMessageId]);

  // Expose scrollToBottom function to parent components
  useImperativeHandle(ref, () => ({
    scrollToBottom
  }), []);

  return (
    <Box
      ref={scrollRef}
      sx={{
        flex: 1,
        overflowY: "auto",
        overflowX: "hidden",
        p: 2,
        display: "flex",
        flexDirection: "column",
        gap: 2,
        minHeight: 0, // Allow flex item to shrink below content size
        maxHeight: '100%', // Ensure it doesn't exceed container
        scrollBehavior: 'smooth', // Smooth scrolling
        '&::-webkit-scrollbar': {
          width: '6px',
        },
        '&::-webkit-scrollbar-track': {
          backgroundColor: 'transparent',
        },
        '&::-webkit-scrollbar-thumb': {
          backgroundColor: 'rgba(0,0,0,0.2)',
          borderRadius: '3px',
        },
        '&::-webkit-scrollbar-thumb:hover': {
          backgroundColor: 'rgba(0,0,0,0.3)',
        },
      }}
    >
      {safeMessages.map((msg, index) => (
        <Box key={msg.id || `msg-${index}`} data-message-id={msg.message_id ?? undefined} sx={{ display: "contents" }}>
          <MessageItem
            message={msg}
            sessionId={sessionId}
            onOrchestratorUpdate={onOrchestratorUpdate}
          />
        </Box>
      ))}
    </Box>
  );
});

MessageList.displayName = "MessageList";

MessageList.propTypes = {
  messages: PropTypes.array,
  sessionId: PropTypes.string,
  onOrchestratorUpdate: PropTypes.func,
  focusMessageId: PropTypes.number,
  onFocused: PropTypes.func,
};

export default MessageList;
