// frontend/src/hooks/usePageFileDrop.js
// Makes the whole page a drop target for local files, for pages whose layout
// has no single element to hang useFileDropZone on.
//
//   const drop = usePageFileDrop({ onFiles: (files) => load(files) });
//   <RecipeDropOverlay active={drop.isDragActive} label="..." />
//
// The drop is taken on the window after the page's own handlers, so a drop
// zone inside the page that takes a drop (and stops it) keeps its behaviour.
// Like useFileDropZone, only drags that carry files are taken.

import { useEffect, useRef, useState } from "react";

const carriesFiles = (event) => Array.from(event.dataTransfer?.types || []).includes("Files");

/**
 * @param {object} opts
 * @param {function(File[]): void} opts.onFiles called with the dropped files
 * @param {boolean} [opts.enabled=true]
 * @returns {{isDragActive: boolean}}
 */
export default function usePageFileDrop({ onFiles, enabled = true }) {
  const [isDragActive, setIsDragActive] = useState(false);
  const onFilesRef = useRef(onFiles);
  onFilesRef.current = onFiles;

  useEffect(() => {
    if (!enabled) return undefined;
    let depth = 0;
    const enter = (event) => {
      if (!carriesFiles(event)) return;
      depth += 1;
      setIsDragActive(true);
    };
    const over = (event) => {
      if (!carriesFiles(event)) return;
      event.preventDefault();
    };
    const leave = (event) => {
      if (!carriesFiles(event)) return;
      depth = Math.max(0, depth - 1);
      if (depth === 0) setIsDragActive(false);
    };
    const drop = (event) => {
      if (!carriesFiles(event) || event.defaultPrevented) return;
      event.preventDefault();
      const files = Array.from(event.dataTransfer?.files || []);
      if (files.length) onFilesRef.current?.(files);
    };
    const settle = () => { depth = 0; setIsDragActive(false); };
    // Enter and leave are counted while the event travels down, so a zone
    // inside the page that stops them does not leave the highlight stuck.
    window.addEventListener("dragenter", enter, true);
    window.addEventListener("dragleave", leave, true);
    window.addEventListener("drop", settle, true);
    window.addEventListener("dragend", settle, true);
    window.addEventListener("dragover", over);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragenter", enter, true);
      window.removeEventListener("dragleave", leave, true);
      window.removeEventListener("drop", settle, true);
      window.removeEventListener("dragend", settle, true);
      window.removeEventListener("dragover", over);
      window.removeEventListener("drop", drop);
      setIsDragActive(false);
    };
  }, [enabled]);

  return { isDragActive: enabled && isDragActive };
}
