// What chat replies, the streaming reply and artifact cards hand to
// react-markdown. Declared once, at module level: an object written inline in
// JSX is a new set of component types on every render, so react-markdown
// remounted every code block (and highlighted it again) each time the reply
// grew by a token.
import React from "react";
import PropTypes from "prop-types";
import remarkGfm from "remark-gfm";
import CodeHighlighter from "../common/CodeHighlighter";
import { guardedMediaSrc } from "../../utils/assetGuard";

export const CHAT_REMARK_PLUGINS = [remarkGfm];

// Offline-first: never load a remote image URL from message markdown.
function MarkdownImage({ src, alt, ...props }) {
  return <img {...props} src={guardedMediaSrc(src)} alt={alt || ""} />;
}

MarkdownImage.propTypes = { src: PropTypes.string, alt: PropTypes.string };

function MarkdownCode({ inline, className, children, node: _node, ...props }) {
  const match = /language-(\w+)/.exec(className || "");
  return !inline && match ? (
    <CodeHighlighter language={match[1]} PreTag="div" {...props}>
      {String(children).replace(/\n$/, "")}
    </CodeHighlighter>
  ) : (
    <code className={className} {...props}>
      {children}
    </code>
  );
}

export const CHAT_MARKDOWN_COMPONENTS = {
  img: MarkdownImage,
  code: MarkdownCode,
};
