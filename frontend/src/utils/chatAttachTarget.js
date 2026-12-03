/**
 * Where "attach this picture to my next message" goes from outside the chat
 * composer (the camera's "Use this frame"). The mounted composer registers
 * itself; the latest registration wins.
 */

const targets = [];

/** @returns {() => void} unregister */
export function registerChatAttachTarget(addFiles) {
  targets.push(addFiles);
  return () => {
    const i = targets.lastIndexOf(addFiles);
    if (i >= 0) targets.splice(i, 1);
  };
}

/** Hand files to the open composer; false when no composer is open. */
export function attachToChat(files) {
  const target = targets[targets.length - 1];
  if (!target) return false;
  target(files);
  return true;
}
