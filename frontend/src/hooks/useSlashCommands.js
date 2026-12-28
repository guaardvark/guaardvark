import { useState, useCallback, useEffect, useRef } from "react";
import { getAllCommands, getBuiltInCommands, filterCommands, parseCommand } from "../utils/slashCommandRegistry";
import { translate } from "../i18n";
import { chatHasTools } from "../config/profile";
import { useAppStore } from "../stores/useAppStore";

/**
 * Shared slash command hook for all chat inputs.
 *
 * @param {Object} config
 * @param {React.RefObject} config.inputRef — TextField DOM ref for Popper anchoring
 * @param {Function} config.addMessage — add message to chat display: ({ role, content, type, tempId })
 * @param {Function} config.updateMessage — update message by tempId: (tempId, updates)
 * @param {Function} config.onSendMessage — existing send callback for normal chat flow
 * @param {Function} config.setInputText — set the input text (for command insertion)
 * @param {Object} config.chatState — { sessionId, projectId, onPlanCreated, voiceContext }
 */
export default function useSlashCommands({ addMessage, updateMessage, onSendMessage, setInputText, chatState }) {
  const [allCommands, setAllCommands] = useState(getBuiltInCommands());
  const profile = useAppStore((state) => state.profile);
  const [filteredCommands, setFilteredCommands] = useState([]);
  const [popupVisible, setPopupVisible] = useState(false);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [isCommand, setIsCommand] = useState(false);
  const currentInput = useRef("");

  // Fetch DB commands on mount
  useEffect(() => {
    getAllCommands().then(setAllCommands);
  }, []);

  // Hydrate persisted /imagemodel choice from backend
  useEffect(() => {
    import("./slashCommandHandlers").then((m) => m.hydrateChatImageModel?.());
  }, []);

  const handleInputChange = useCallback((text) => {
    currentInput.current = text;
    const trimmed = text.trim();

    if (trimmed.startsWith("/")) {
      setIsCommand(true);
      const matches = filterCommands(allCommands, trimmed).filter((c) => chatHasTools(profile, c.needs));
      setFilteredCommands(matches);
      setPopupVisible(matches.length > 0);
      setSelectedIndex(0);
    } else {
      setIsCommand(false);
      setPopupVisible(false);
      setFilteredCommands([]);
    }
  }, [allCommands, profile]);

  const executeCommand = useCallback(async (text) => {
    const { name, args } = parseCommand(text);

    // Find the command in registry
    const cmd = allCommands.find((c) => c.name === name);
    if (!cmd) return { handled: false };
    if (!chatHasTools(profile, cmd.needs)) {
      addMessage?.({
        role: "system",
        content: translate("messages.slash.notInProfile", { command: name, profile: profile.label }),
        tempId: `off-${Date.now()}`,
      });
      return { handled: true };
    }

    // Route to handler — each handler is imported from the execution module
    try {
      const { executeBuiltinCommand } = await import("./slashCommandHandlers");
      return await executeBuiltinCommand(name, args, {
        addMessage, updateMessage, onSendMessage, chatState, allCommands,
      });
    } catch (err) {
      console.error("Command execution error:", err);
      addMessage?.({
        role: "system",
        content: translate("messages.slash.commandFailed", { reason: err.message }),
        tempId: `err-${Date.now()}`,
      });
      return { handled: true };
    }
  }, [allCommands, profile, addMessage, updateMessage, onSendMessage, chatState]);

  const selectCommand = useCallback((cmd, options = {}) => {
    setPopupVisible(false);
    const inputText = options.inputText ?? currentInput.current;
    const exactCommand = inputText.trim().toLowerCase() === cmd.name.toLowerCase();
    const shouldExecute =
      cmd.args === "none" || (options.executeIfExact === true && exactCommand);

    if (shouldExecute) {
      // Exact optional commands like /agent should toggle immediately on Enter.
      executeCommand(cmd.name);
      if (setInputText) setInputText("");
    } else {
      // Insert command + space, user types args
      if (setInputText) setInputText(cmd.name + " ");
    }
  }, [executeCommand, setInputText]);

  const handleKeyDown = useCallback((event) => {
    if (!popupVisible) return;

    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        event.stopPropagation();
        setSelectedIndex((prev) => Math.min(prev + 1, filteredCommands.length - 1));
        break;
      case "ArrowUp":
        event.preventDefault();
        event.stopPropagation();
        setSelectedIndex((prev) => Math.max(prev - 1, 0));
        break;
      case "Enter":
      case "Tab":
        event.preventDefault();
        event.stopPropagation();
        if (filteredCommands[selectedIndex]) {
          selectCommand(filteredCommands[selectedIndex], {
            executeIfExact: event.key === "Enter",
            inputText: currentInput.current,
          });
        }
        break;
      case "Escape":
        event.preventDefault();
        event.stopPropagation();
        setPopupVisible(false);
        break;
      default:
        break;
    }
  }, [popupVisible, filteredCommands, selectedIndex, selectCommand]);

  return {
    popupVisible,
    filteredCommands,
    selectedIndex,
    handleInputChange,
    handleKeyDown,
    selectCommand,
    executeCommand,
    isCommand,
  };
}
