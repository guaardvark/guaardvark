---
name: research
description: >-
  Search the web, read a page, audit a page's title and description for SEO, and read a long file or report part by part through Guaardvark, from the user's own machine. Use when the answer is not in the user's documents and needs the live web, when the user names a URL to read or check, asks for an SEO look at a page, or asks a question about the whole of a long document or source file.
---

# Web research and long sources with Guaardvark (MCP tools)

Everything here is the `guaardvark` MCP server. For the user's own indexed documents use the `knowledge` skill first; come here when the answer is on the web or the source is too long to read in one go.

## The web is off until the user turns it on

`web_search`, `fetch_url` and `analyze_website` need Network Access set to Internet with Web search on (Studio, Settings). A new install has it off, and a call then fails saying so. Relay that and stop: it is the user's switch, not yours. Reading `GET ${GUAARDVARK_URL:-http://localhost:5000}/api/settings/network_access` to show the mode is fine; changing it is not.

Private and local addresses are refused, also after a redirect. Do not try to route around that.

## Tools

| tool | use |
|---|---|
| `web_search` | `query`: a ranked list of titles, snippets and URLs for a query of up to 300 characters; `max_results` 1 to 20. `source` names the service that answered. `no_results: true` means it found nothing: say so |
| `fetch_url` | `url`: the title, description and main text of one page the user named. Pass `query` (the user's question) to get the passage about it instead of the top of the page |
| `analyze_website` | `url` (a bare domain gets https://): an SEO report on one public page, computed without a model: title and meta description with their lengths checked against 30-60 and 120-160 characters, word count, reading time, readability, https. `analysis_type`: `full`, `seo`, `structure` or `content` |
| `scan` | reads a whole long source part by part for one question and returns what it found with line numbers or pages. `source` is a code path, an indexed document's filename as `list_documents` prints it, or a kept result (`R3`); `question` is a full question. Slow: one model call per part |
| `read_result` | more of an earlier result that was cut short. When a result says it is kept as `R3`, pass `id: "R3"` with `start_line`, or `pattern` to list matching lines |
| `note` | keeps a finding in the notes for this chat: the fact, where it is, what is still to check. About 1,500 characters; rewrite shorter with `replace: true` when full |

## Pattern

1. One fact from a known page: `fetch_url` with the question as `query`.
2. An open question: `web_search`, then `fetch_url` on the two or three results that look right. A snippet is not a source; read the page before quoting it.
3. A question about all of something (every place X happens, what a 300-page report says about Y): `scan`. Say first that it takes minutes.
4. Give the URL for every claim that came from the web, and the page or line for every claim from `scan`.

## What leaves the machine

A `web_search` query is sent to the search service named in `source`, and a fetch contacts the page's own server. Nothing else goes out: not the user's documents, not their prompts. Keep the user's private text out of search queries and out of URLs; search for the public thing they asked about.

## Rules

- When search fails or is refused, the call says why. Quote it. Do not answer from general knowledge as if the search had worked.
- `analyze_website` reads one page and reports measurements. It is not a crawl and does not read Open Graph tags; say that when the user asks for more.
- To run a search or an audit later, use the `schedule` skill (`feature: "research"`, or `tool: "analyze_website"`).
