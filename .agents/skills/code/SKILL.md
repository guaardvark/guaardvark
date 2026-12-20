---
name: code
description: >-
  Code intelligence over repositories Guaardvark has indexed: semantic code search, exact-text search, file listing, PageRank repository map, import dependency graph, reading one class or function, analysis and generated rewrites, plus the System Mapper, self-improvement status and, where the owner allows it, a fix request to the self-improvement engine. Use when the user asks where something is implemented, how modules depend on each other, or wants an architecture map of an indexed repo.
---

# Code intelligence with Guaardvark (MCP tools)

| tool | use |
|---|---|
| `list_code_repositories` | which folders are marked as repositories (gives the folder id) |
| `search_codebase` | search Guaardvark's own source: by meaning once a code search index is built (System Map page), otherwise by words and names |
| `search_code` | case-insensitive regex across files |
| `list_code_files` | directory listing to orient |
| `read_code` | a file, or a line range of it (`start_line`, `end_line`); large files come back in pages |
| `read_ast_node` | one class or function by name from a Python file |
| `get_repository_map` | PageRank-ranked architectural map for a folder id |
| `get_dependency_graph` | file-level import graph for a folder id |
| `analyze_code` | structure, patterns, improvement notes for a file |
| `codegen` | a complete modified version of a file from instructions (writes a new file) |
| `verify_change` | confirm text now exists in a file after an edit |
| `check_inbound_change` | read a change against the checkout's inbound guard rules before it lands: `range` (`main...feature`, `HEAD~3..HEAD`) for commits already in git, or `filepath` + `new_text` (and `old_text`) for one edit. Answers ALLOW, HOLD or BLOCK with the findings. Reads only; nothing is recorded |
| `map_codebase` | run the System Mapper: the most severe findings, then the numbers |
| `system_map_query` | ask the System Mapper about Guaardvark's code: `where <feature>`, `module <path>`, `symbol <name>` (callers, callees), `route <path>`, `tool <name>`, `subsystem <name>`, `impact <path>` (dependents, tests to run, the worker processes that run it), `findings <scope>`, `runtime [process]` (each process, its queues and how its tasks share the GPU), `flow <route or task>` (a tree from the entry to the worker processes and the GPU) |
| `self_improvement_status` | can the self-improvement engine run (lock, flag, already running) |
| `swarm_status` | the coding swarm (see the swarm skill) |

## Pattern

1. `list_code_repositories` → folder id.
2. `get_repository_map` for the shape, `search_codebase` for the question.
3. Read the exact code (`read_code` / `read_ast_node`) before answering; quote file and line.
4. Edits: make them with your own editor tools in the user's checkout; `verify_change` afterwards.

## Asking the self-improvement engine for a fix: `submit_improvement`

Offered only when the owner switched on **Start self-improvement fixes** under Settings → Agents → Outside agents (`GET /api/settings/outside_agents` shows it). If the tool is not in your list, the switch is off: say so and do not turn it on yourself.

- `description`: what to investigate and fix, with the symptom and where it shows. `target_files`: optional paths to focus on. `priority`: `low`, `medium` or `high`.
- The engine works on Guaardvark's own code and stages its fix for the owner's review; nothing is merged by this call. Check `self_improvement_status` first: when the engine is locked, switched off or already running, the tool refuses with that reason, and you relay it.
- Use it for a defect in Guaardvark itself. A change in the user's own project is yours to make with your own editor tools.

## Rules

- These tools read Guaardvark's index, which can lag the working tree; when it matters, read the file from disk too.
- `map_codebase`, `system_map_query` and `self_improvement_status` are read-only. Dispatching a fix is the owner's to allow: it is done in the Studio unless they switched `submit_improvement` on for outside agents.
