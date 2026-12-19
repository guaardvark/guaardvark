// The syntax highlighter itself, loaded on demand by CodeHighlighter.jsx.
//
// "Prism" from react-syntax-highlighter bundles every Prism grammar (about
// 300; roughly 1 MB of source) and was imported by the chat, so all of it
// loaded with the first page. PrismLight with the languages a chat reply,
// a tool card or a diff actually uses is a fraction of that; any other
// language shows as plain text.
import React from "react";
// The file itself, not the package index: the index also exports the full
// Prism build, whose import registers every grammar on the shared refractor.
import PrismLight from "react-syntax-highlighter/dist/esm/prism-light";
import a11yDark from "react-syntax-highlighter/dist/esm/styles/prism/a11y-dark";
import javascript from "react-syntax-highlighter/dist/esm/languages/prism/javascript";
import jsx from "react-syntax-highlighter/dist/esm/languages/prism/jsx";
import typescript from "react-syntax-highlighter/dist/esm/languages/prism/typescript";
import tsx from "react-syntax-highlighter/dist/esm/languages/prism/tsx";
import python from "react-syntax-highlighter/dist/esm/languages/prism/python";
import bash from "react-syntax-highlighter/dist/esm/languages/prism/bash";
import shellSession from "react-syntax-highlighter/dist/esm/languages/prism/shell-session";
import powershell from "react-syntax-highlighter/dist/esm/languages/prism/powershell";
import json from "react-syntax-highlighter/dist/esm/languages/prism/json";
import yaml from "react-syntax-highlighter/dist/esm/languages/prism/yaml";
import toml from "react-syntax-highlighter/dist/esm/languages/prism/toml";
import ini from "react-syntax-highlighter/dist/esm/languages/prism/ini";
import sql from "react-syntax-highlighter/dist/esm/languages/prism/sql";
import css from "react-syntax-highlighter/dist/esm/languages/prism/css";
import markup from "react-syntax-highlighter/dist/esm/languages/prism/markup";
import diff from "react-syntax-highlighter/dist/esm/languages/prism/diff";
import markdown from "react-syntax-highlighter/dist/esm/languages/prism/markdown";
import java from "react-syntax-highlighter/dist/esm/languages/prism/java";
import c from "react-syntax-highlighter/dist/esm/languages/prism/c";
import cpp from "react-syntax-highlighter/dist/esm/languages/prism/cpp";
import csharp from "react-syntax-highlighter/dist/esm/languages/prism/csharp";
import go from "react-syntax-highlighter/dist/esm/languages/prism/go";
import rust from "react-syntax-highlighter/dist/esm/languages/prism/rust";
import php from "react-syntax-highlighter/dist/esm/languages/prism/php";
import ruby from "react-syntax-highlighter/dist/esm/languages/prism/ruby";
import kotlin from "react-syntax-highlighter/dist/esm/languages/prism/kotlin";
import swift from "react-syntax-highlighter/dist/esm/languages/prism/swift";
import docker from "react-syntax-highlighter/dist/esm/languages/prism/docker";

const LANGUAGES = {
  "javascript": javascript,
  "jsx": jsx,
  "typescript": typescript,
  "tsx": tsx,
  "python": python,
  "bash": bash,
  "shell-session": shellSession,
  "powershell": powershell,
  "json": json,
  "yaml": yaml,
  "toml": toml,
  "ini": ini,
  "sql": sql,
  "css": css,
  "markup": markup,
  "diff": diff,
  "markdown": markdown,
  "java": java,
  "c": c,
  "cpp": cpp,
  "csharp": csharp,
  "go": go,
  "rust": rust,
  "php": php,
  "ruby": ruby,
  "kotlin": kotlin,
  "swift": swift,
  "docker": docker,
};

for (const [name, grammar] of Object.entries(LANGUAGES)) {
  PrismLight.registerLanguage(name, grammar);
}

export const codeStyle = a11yDark;

export default function CodeHighlighterImpl({ style = a11yDark, children, ...props }) {
  return (
    <PrismLight style={style} {...props}>
      {children}
    </PrismLight>
  );
}
