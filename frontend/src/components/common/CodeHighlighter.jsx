import React, { Suspense } from "react";
import PropTypes from "prop-types";
import lazyWithReload from "../../utils/lazyWithReload";

// The highlighter and its grammars are a chunk of their own, fetched the first
// time a code block is shown instead of with the first page. Until it arrives
// the code shows as plain preformatted text, so nothing jumps or goes missing.
const CodeHighlighterImpl = lazyWithReload(() => import("./codeHighlighterImpl"));

const PLAIN = {
  margin: "0.5em 0",
  padding: "1em",
  overflow: "auto",
  borderRadius: "0.3em",
  background: "#2b2b2b",
  color: "#f8f8f2",
  fontFamily: "Consolas, Monaco, 'Andale Mono', 'Ubuntu Mono', monospace",
  fontSize: "inherit",
  whiteSpace: "pre",
};

function PlainCode({ children, customStyle }) {
  return (
    <pre style={{ ...PLAIN, ...(customStyle || {}) }}>
      <code>{children}</code>
    </pre>
  );
}

PlainCode.propTypes = {
  children: PropTypes.node,
  customStyle: PropTypes.object,
};

/**
 * A highlighted code block: the props of react-syntax-highlighter's
 * highlighter (language, PreTag, customStyle, wrapLongLines, ...), with the
 * a11yDark style unless another is given.
 */
export default function CodeHighlighter(props) {
  return (
    <Suspense fallback={<PlainCode customStyle={props.customStyle}>{props.children}</PlainCode>}>
      <CodeHighlighterImpl {...props} />
    </Suspense>
  );
}

CodeHighlighter.propTypes = {
  children: PropTypes.node,
  customStyle: PropTypes.object,
};
