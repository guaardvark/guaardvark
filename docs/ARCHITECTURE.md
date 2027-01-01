# Architecture & Setup Guide

This file provides an architecture overview plus setup/build/test guidance for the project — useful for both human contributors and AI coding agents (e.g. Claude Code).

## What this is

Guaardvark is a self-hosted, offline-first AI workstation: a Flask backend, a React/Vite frontend, a Python CLI (`guaardvark`), and eleven plugins, most of them GPU services. Everything runs locally by default. The exhaustive feature/model/tool enumeration lives in `CAPABILITIES.md`; the marquee overview is in `README.md`.

## Running & developing

`./start.sh` is the single entry point. On first run it provisions everything: PostgreSQL, Redis, the Python venv (`backend/venv`), Node modules, schema sync, frontend build, and all services (Flask API on `:5000`, Vite UI on `:5173`). Useful flags: `--test` (health diagnostics), `--no-browser`, `--no-auto-build`, `--no-voice`. `./stop.sh` stops services; `./killswitch.sh` is the emergency full-stop (locks the codebase in the DB, kills Celery + agents — see Safety below).

For iterative work, run services individually rather than re-running `start.sh`:

```bash
# Backend (from repo root, venv active)
source backend/venv/bin/activate
export FLASK_APP=backend.app GUAARDVARK_ROOT=$(pwd)
flask run --debug --host=0.0.0.0 --port=5000

# Frontend (dev server, HMR)
cd frontend && npm run dev -- --host --port=5173
```

## LAN / remote access

Both servers already bind to `0.0.0.0` (Flask `FLASK_RUN_HOST`, Vite `server.host`/`preview.host`), so they're reachable at the host's LAN IP. Which devices the backend then answers is Network Access (Settings → Network Access, `backend/utils/network_access.py`): Off answers this machine only, Local network also private and link-local addresses, Internet everyone; a fresh install starts Off. These allowlists gate a browser arriving from a non-localhost origin, and any request arriving under a name:

- `VITE_ALLOWED_HOSTS` — comma-separated hosts/IPs added to Vite's host check (`vite.config.js`). Without your LAN IP here, Vite returns **"Blocked request."** Use `all` to disable the check (trusted nets only).
- The backend's origin list (`backend/utils/cors_policy.py`), used by Flask's CORS, the Socket.IO `cors_allowed_origins` check and the sign-in cookie. It holds this install's own pages only: `VITE_PORT` and `FLASK_PORT` on localhost, 127.0.0.1, [::1], every IPv4 address of this machine, its hostname, `<hostname>.local` and the exact names in `VITE_ALLOWED_HOSTS`, so the UI opened at the LAN IP or the machine's name needs no setting. The socket handshake's `Origin` is checked even though Vite proxies the connection. `VITE_FRONTEND_URL` and `GUAARDVARK_CORS_ORIGINS` (comma-separated origins) add a reverse proxy or another name. A page served anywhere else, another device on the LAN included, cannot read the backend's replies; the one exception is the Interconnector's status, register and heartbeat routes, which accept any private-network or loopback origin. A client node's Settings page calls only its master's status route from the browser (Test Connection); it enrols and heartbeats through its own backend, which signs those calls (see the Interconnector paragraph below), so a page gains nothing from the other two.
- The backend's Host check (`backend/utils/host_check.py`), the backend port's counterpart to Vite's. A request addressed to a name that is not an IP address, `localhost`, this machine's hostname (its first label, `<first label>.local`), a name in `VITE_ALLOWED_HOSTS` (`.suffix` entries read as Vite reads them; `all` turns both checks off), or the host of `VITE_FRONTEND_URL`, an absolute `VITE_API_BASE_URL` or `VITE_SOCKET_URL`, or an origin in `GUAARDVARK_CORS_ORIGINS` is answered 421 `host_not_allowed` before Socket.IO or any route runs. This is what stops DNS rebinding: a page whose name was pointed at this machine is same-origin with itself, so no Origin check can tell it apart. Any IP address passes, since a browser sends one only when it connected to that address with no name lookup. The dev and preview proxies send `Host: 127.0.0.1:<FLASK_PORT>`, so the UI passes under any name Vite allowed.

`start.sh` builds the frontend and serves the **production build via `vite preview`**, which does *not* share the `server:` block — so `vite.config.js` repeats host-allowlist + `/api`+`/socket.io` proxy under a `preview:` block (one `allowedHosts` and one `proxy` for both). The frontend calls relative `/api` and connects the socket to `window.location.origin`, relying on that proxy. `./start.sh --dev-server` (or `GUAARDVARK_FRONTEND_SERVE=dev` in `.env`) serves `frontend/src` with the dev server instead, for work on the interface; a start whose build did not finish does the same for that start. A served build does not pick up an edited file: when an Interconnector update, a self-edit or the Code Editor changes a file under `frontend/` while Guaardvark runs, the backend starts `scripts/frontend_rebuild.py`, which builds into `frontend/dist.next`, swaps it in for `frontend/dist` when it has finished, and the update notice then offers the page reload (`backend/utils/frontend_serve.py`). An edit made outside those paths (your own editor, `git pull`) shows after the next `start.sh`, or at once under `--dev-server`. The preview server answers a request under `/assets/` for a file the build does not have with a 404 (not the `index.html` fallback page routes get), and serves the files it does have, whose names carry a content hash, as cacheable for good; a tab opened before a rebuild that asks for a replaced chunk reloads once onto the new build. `VITE_ALLOWED_HOSTS` is read when the frontend server starts, so re-run `start.sh` after changing it. Caution: this exposes the API (chat and the agent it drives, generation, the document library) to anyone on the LAN — only on a trusted network, never port-forwarded to the internet.

Some routes answer only the Guaardvark machine itself, or a caller that sends `GUAARDVARK_API_KEY` in the `X-API-Key` header or is a browser signed in with it (the full list is in `backend/utils/auth_guard.py`), among them code execution, restarting Guaardvark (`/api/reboot`), every backup route (`/api/backups`), file writes, `/outputs/`, direct tool execution (`/api/tools/execute`, `/api/tools/jobs/`, `/api/chat/unified/direct-tool`), running an agent outside the chat (`/api/agents/execute`, `/api/agent/chat`, `/api/orchestrator/`), self-improvement runs, adding a library folder and everything under `/api/automation/`. Chat itself is open to the devices Network Access lets in, and a tool that asks first shows its card there; a yes on that card counts only from this machine or with the key (`caller_may_approve_tools`), as does approving a plan together with its tools, and a turn from another device without the key does not use what was approved ahead of time. Once a key is set, every caller needs it, the Guaardvark machine included. Trust local network (a sub-option of Settings → Network Access that counts under Local network and Internet; `GUAARDVARK_TRUST_LOCAL_NETWORK=1` in `.env`, where the older name `GUAARDVARK_NETWORK_ACCESS` is still read) opens every protected route to the Guaardvark machine and to private, loopback and link-local addresses, key or not, except the routes that run a program a caller supplies or names (the Code Editor's Run under `/api/code-execution/`, `/api/tools/execute`, `/api/automation/mcp/execute`, MCP server writes, connect and reload, running an agent or a chat tool directly, self-improvement, putting back an agent's edits, and changing the chat's always-approved tools; `RUNS_CODE_PATHS`, `RUNS_CODE_MUTATION_PREFIXES` and `RUNS_CODE_MUTATION_SUFFIXES` in `auth_guard.py`), the backup routes, since a backup is a copy of the install (`BACKUP_PREFIXES`), the Interconnector's operator routes (`FLEET_*` in `auth_guard.py`), and the routes that change Network Access or Trust local network (`NETWORK_CONTROL_MUTATION_PREFIXES`), which keep answering this machine, or the key, from every other device; other addresses still need the key, and under Docker it stays off because every request arrives from Docker's network. Code the editor runs gets a fresh temporary working folder and only the environment variables `backend/api/code_execution_api.py` lists (`ENV_PASSTHROUGH`), not the backend's secrets; that keeps them out of the output, not away from the code, which runs as the same user. A CORS preflight (an OPTIONS request Flask answers without running a view) is not checked, since browsers never send credentials on one; the request that follows is. Before that check, every request other than GET, HEAD and OPTIONS that a browser reports as sent by a page that is not this install's (an `Origin` CORS would not answer and that is not the address the request went to, `Origin: null`, or `Sec-Fetch-Site: cross-site` without an `Origin`) is refused with `cross_site_request` (`backend/utils/cross_site_guard.py`); requests without those headers, from the CLI, the MCP server and other machines, are not. A browser signs in once in Settings → Access: the key goes to `POST /api/auth/session`, which answers with an HttpOnly, SameSite=Strict cookie holding `HMAC(key, "guaardvark-session-v1")`, not the key (`backend/utils/api_session.py`); the page never stores the key, and replacing or removing it signs every browser out. The cookie rides on same-origin requests, which is how the app reaches `/api` through the dev and preview servers and the Docker nginx; only an absolute cross-origin `VITE_API_BASE_URL` makes the app add `credentials: "include"` for that backend (`frontend/src/api/apiAuth.js`), which the backend's CORS allows for its own frontend origins. A cookie sent from another origin's page (`Sec-Fetch-Site` other than same-origin, unless the page is one of this install's frontend origins in `backend/utils/cors_policy.py`) is refused, which covers another app on the same host but a different port, the one case SameSite does not. The Guaardvark machine creates the key in the same panel, and a signed-in browser replaces or removes it (`/api/auth/key`); where a route refuses a browser, the page says what to do and links there. Agent screen captures (`/api/tools/screenshots/`) also open from a link signed for that one file (`backend/utils/screenshot_urls.py`), which is what chat shows; deleting `data/.screenshot_url_secret` revokes every such link. `GUAARDVARK_PROTECT_TOOL_ENDPOINTS=false` opens tool jobs and automation to the LAN again, but not `/api/tools/execute` or the MCP routes that run a program. The check uses the address a request arrives from, and trusts a forwarded address only from a proxy on the Guaardvark machine itself, which the built-in one is.

The Interconnector's operator routes (its settings and fleet key, the node list, machines joining the fleet, file-change approvals, broadcasts, manual sync, applying master updates, connection tests) are protected the same way and, like the routes that run code, are not opened by Trust local network: from another device they need the key. Machines prove who they are with their own keys (`backend/utils/node_auth.py`): each holds an Ed25519 key in `~/.guaardvark/node_ed25519.pem`. A client enrols through its own backend (Settings → Interconnector saves and enrols; the periodic heartbeat retries), sending the fleet key, its public key and a signature by it; the master lists it under "Machines joining the fleet" with its key fingerprint, and once the operator approves it there, hands it a certificate valid for 24 hours and renewed through the heartbeat. Every call between machines (heartbeats, pulls of data, code and credentials, master broadcasts and directives, requests the cluster proxy forwards and its Socket.IO handshake) is signed over its method, path, query, body hash and time. The master's node routes, a client's broadcast-sync and directive routes, and a node's Socket.IO handshake refuse a call that is unsigned, more than 30 seconds off, replayed, certified by another master, or naming another machine than the signer; a workload the cluster proxy forwards lands on a route that is open to the LAN anyway. A client takes a broadcast sync or a directive only with its master's own signature, the key it pinned at enrolment. `scripts/fleet_sim.py` drives one to a thousand simulated machines through all of this against a real master.

Remote Access (`plugins/remote_access/`, off until its switch in Settings is turned on) is how the phone app reaches a machine without the machine's key: a sidecar pairs each phone by QR code at the machine, gives it its own revocable token, and forwards its requests to the backend on 127.0.0.1, holding back the routes that run code until that phone is allowed them. It listens on 8211 (HTTPS, home network), 8212 (the pairing page, on 127.0.0.2 or ::1, which the userspace tailscaled does not forward to; 127.0.0.1:8212 answers health only) and 8213 (127.0.0.1 only, where Tailscale hands over requests from away), follows Network Access, and downloads Tailscale only from its page's Install. Its README has the QR format, the route lists and the audit that keeps them current.

A client that joined before machines had their own keys is updated through the Interconnector itself, so an updated master still answers its unsigned heartbeat, pulls, pushes, manifest and outputs on the old rule (the fleet key, when the master requires one) for a transition window (`backend/services/interconnector_transition.py`): only for a node row with no enrolment, only from the address on record for it (a heartbeat its own backend sends naming it moves that record; a browser page's only keeps it alive), and only while the window is open. The window opens once by itself, for 48 hours, the first time such a client calls the updated master; the master's Settings → Interconnector shows it and the machines still on the old rule, and closes it or opens it again (`POST /api/interconnector/transition`). A machine that has enrolled is never taken on the old rule again. Every request taken that way is logged.

## Tests & lint

```bash
python3 run_tests.py                              # full suite: installs deps, runs migrations, then pytest
python3 -m pytest backend/tests/test_rules.py -vv # single file (set GUAARDVARK_MODE=test, DISABLE_CELERY=true)
cd frontend && npm run lint                        # eslint, --max-warnings 0
cd frontend && npm run test                        # vitest (jsdom)
scripts/lint.sh                                    # flake8 (syntax-only: E9,E11,F63,F7,F82) + black --check
```

`run_tests.py` forces `GUAARDVARK_MODE=test` and `DISABLE_CELERY=true`; replicate those env vars when running pytest directly. Every run needs `DATABASE_URL` set to a test database (`postgresql://nobody@127.0.0.1:1/none`, or a name containing `test` or `scratch`); the root `conftest.py` refuses any other, and starts the backend's background loops with an empty body unless a test asks for the `background_loops` fixture. Backend tests are under `backend/tests/` (mirrors source: `api/`, `services/`, `models/`, `integration/`); shared fixtures in `conftest.py`.

## Architecture

**App bootstrap (`backend/app.py`).** A Flask app singleton built by `create_app()`, guarded so it runs **exactly once per process** (`get_or_create_app()` is the accessor — never call `create_app()` directly). Holds SocketIO, SQLAlchemy, Celery, and an Executor. The `__name__ == "__main__"` guard at the top aliases `backend.app` into `sys.modules` to prevent a dual-import that would create a second Flask app and corrupt shared state.

**Blueprint auto-discovery.** API endpoints in `backend/api/` (about 96 modules ending `_api.py`) are **not** registered manually — `backend/utils/blueprint_discovery.py` scans the directory and registers every Flask blueprint it finds. Add a new endpoint by dropping a module that exports a `Blueprint`; no central wiring needed. (A handful of blueprints with import-order constraints are still registered explicitly near the end of `create_app()`.)

**Tool registry (`backend/tools/` + `backend/services/agent_tools.py`).** About 110 tool classes (subclasses of `BaseTool`), 100+ of them registered into a global registry at startup via `backend/tools/tool_registry_init.py`. Tools carry a **category** (content, generation, desktop, agent_control, system, browser, etc.) and flags (`is_dangerous`, `requires_approval`). These categories/flags are what the MCP policy gates on — see below.

**AgentBrain (`backend/services/agent_brain.py`).** Three-tier router every chat message enters at Tier 1 and escalates only if needed: **Reflex** (<100ms, pattern match, 0 LLM calls) → **Instinct** (single pre-warmed shot) → **Deliberation** (full ReACT loop). Telemetry appends to `logs/tier_telemetry.jsonl`. State lives in `backend/services/brain_state.py`.

**MCP (`backend/mcp/`).** Bidirectional. The **server** runs on stdio (`python -m backend.mcp`) or over streamable HTTP (`python -m backend.mcp http`, at `http://127.0.0.1:8788/mcp` by default; `--host` and `--port` change it). The HTTP mode has no authentication, so it binds to loopback unless told otherwise, and it refuses a request addressed to a name that is not this machine's (`backend/utils/host_check.py`). Either way it exposes tools/resources to external clients under a strict **default-deny** policy (`backend/mcp/config.py`): the `desktop`, `agent_control`, `system`, `test_execution`, `browser`, and `mcp` categories are hidden, plus anything flagged dangerous/approval-required. Only the generated-media folders of `data/outputs/` (`DEFAULT_OUTPUT_FOLDERS` in `backend/mcp/config.py`) and files directly in it are served, read-only, as `guaardvark://outputs/...`; chat exports, screenshots, consent records and training work are not. A named toolset (`TOOLSETS` in the same file, at most 15 tools each, chosen with `--toolset`, `GUAARDVARK_MCP_TOOLSET` or `server.tools.toolset`) narrows what the policy exposes to one job, and a call outside it is refused with the name of the toolset that has the tool. Config source of truth is `data/config/mcp.json`; env vars override. **When adding a tool that touches the machine, set its category/flags correctly — that is the security boundary.**

**Async work (Celery).** `backend/celery_app.py` + `backend/tasks/`. Long-running work (video render, training, self-improvement, social outreach, backups, RAG autoresearch) runs as Celery tasks; `celery beat` schedules periodic jobs. `start_celery.sh` starts the `main` worker (queues `health`, `default`, `indexing`, `generation`, `training_gpu`) and the `training` worker; an autoresearch run is routed to the `research` queue, whose worker `backend/services/research_worker.py` starts when a run is queued and which stops itself once idle. Workers use the `spawn` multiprocessing start method. Tasks fetch an app context via `get_or_create_app()`. `start_celery.sh` / `start_redis.sh` / `start_postgres.sh` bring up the dependencies.

**Plugins (`plugins/`).** Each plugin is a self-contained service with a `plugin.json` manifest (id, port, `vram_estimate_mb`, endpoints, config): ollama, comfyui, audio_foundry, upscaling, vision_pipeline, lora_trainer, gpu_embedding, video_editor, swarm, discord and zvec_grep. Plugins run as separate processes on their own ports and are health-checked. `plugins/training` is not a plugin; it holds the fine-tuning notes and helper scripts (`PIPELINE.md`, `scripts/`). No single component owns the GPU: `PluginOperationGate` (`backend/plugins/plugin_manager.py`) lets one GPU plugin start or stop at a time, `backend/services/plugin_bridge.py` starts the plugins a page or pipeline stage needs, and GPU work claims the card through `gpu_session` (`backend/services/gpu_resource_policy.py`). That composes `JobOperationGate` (one exclusive GPU job at a time), `GPUResourceCoordinator` (the cross-process lock) and `GPUMemoryOrchestrator` (the VRAM budget) and, when the job needs the room, frees VRAM held by Ollama, ComfyUI, Audio Foundry or the upscaler before it loads.

**Frontend (`frontend/src/`).** React 19 + Vite + Material UI v9. `pages/` (about 50 page components), `components/` (chat, agent, videoeditor, documents, swarm, …), `stores/` (Zustand for global state, React Context for layout/status). REST via Axios, realtime via `socket.io-client`, code editing via Monaco, graph views via reactflow/d3-force, VNC viewer via `@novnc/novnc`. The Vite config proxies to Flask on `:5000` and includes node polyfills for browser builds.

**CLI (`cli/llx/`).** The `guaardvark` command (Python package `llx`, published to PyPI as `guaardvark`) — a REPL + command catalog (`commands/`, `command_catalog.py`) that talks to the backend, with its own lite server fallback. Version is single-sourced from the repo-root `VERSION` file.

## Database & schema

SQLAlchemy models in `backend/models.py` (about 67 models; `db = SQLAlchemy()` shared instance). **Schema is kept in sync via `scripts/schema_sync.py`, not migration replay** — it creates the tables `models.py` declares that the live DB lacks and stamps Alembic to head (`--check` reports missing tables without changing anything). `db.create_all()` never alters an existing table, so a new column on one also needs an idempotent `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` in the schema reconcile block that `backend/app.py` runs at every start. `start.sh` and `run_tests.py` run schema sync / `scripts/check_migrations.py` automatically. After changing `models.py`, run `python3 scripts/schema_sync.py` (or `--check` in CI). Default DB URL: `postgresql://guaardvark:guaardvark@localhost:5432/guaardvark` (override via `DATABASE_URL`).

## Knowledge index (RAG)

**Storage is PostgreSQL + pgvector**, one table per *(profile, scope, embedding dimension)* —
e.g. `data_guaardvark_global_2560`. The dimension is part of the table name on purpose: switching
embedding models lands in a new table instead of contaminating an existing one. `backend/services/
indexing_service.py` builds it through a single factory (`_make_vector_store`) that
`backend/utils/unified_index_manager.py` also uses, so the two construction sites cannot disagree
about the backend. Set `GUAARDVARK_VECTOR_STORE=simple` to fall back to the on-disk JSON store.

Each table carries a `vector`/`halfvec` embedding column with an **HNSW** index, and a generated
`text_search_tsv` column with a **GIN** index — a persisted sparse index, rather than one rebuilt
per process.

### Three traps when changing the embedding model or the store

1. **HNSW rejects vector columns above 2000 dimensions.** The default embedding model is 2560-dim,
   so the column must be `halfvec` (`use_halfvec=True`, ceiling 4000) **and** the index must use
   `halfvec_cosine_ops` — `vector_cosine_ops` is rejected outright against a halfvec column. Get
   either wrong and Postgres logs a warning at table-creation time and carries on **with no ANN
   index at all**: every query becomes a sequential scan, which looks like "retrieval got slow"
   rather than an error.
2. **Keyword ranking needs length normalisation, and has no IDF.** The sparse leg ranks with
   `ts_rank_cd(..., 34)`. The `34` is `32` (bounded scaling) **plus `2` (divide by document
   length)**, and the length half is not optional: without it a short chunk holding the answer
   ranks below longer chunks that merely mention the query's words more often. Separately,
   `ts_rank_cd` has no IDF at all — a term appearing in 800 chunks scores like one appearing in
   14 — so `PostgresSparseRetriever` selects the *rarest* query terms before broadening a query,
   because Postgres cannot weight terms inside a `tsquery`. Skip either and retrieval still
   works; it just quietly answers with the wrong passage.

3. **The docstore must stay empty on pgvector.** `store_nodes_override` mirrors every node into a
   `SimpleDocumentStore`, and `storage_context.persist()` rewrites that store **in full, as JSON,
   on every ingested document** — so the cost of adding one document grows with the size of the
   corpus already added. It is set only for the file-backed store, which genuinely needs it.
   Re-enabling it against pgvector reintroduces quadratic ingest and, at a few million nodes, a
   `json.dumps` that cannot fit in memory.

All three failures are quiet. None of them raise.

### Retrieval

`search_with_llamaindex()` is the retrieval path; `query_index()` is a thin legacy wrapper and
should not be used for new work. The pipeline is: vector + keyword retrieval fused by
`relative_score` with a per-query adaptive alpha (keyword-ish queries lean sparse, prose leans
dense) → metadata filters enforced **after** fusion → dedup of near-copies (embedding cosine,
per-model threshold in `CHUNK_SIMILARITY_THRESHOLDS_BY_MODEL`) → cross-encoder rerank
(`backend/utils/reranker.py`, admitted against free VRAM; skipped while the card has no room, on the CPU where there is no GPU), whose order is
final; MMR for diversity runs only when the cross-encoder did not → trim to the caller's count.

The keyword leg is `PostgresSparseRetriever`, querying the `text_search_tsv`/GIN index directly.
It tries `websearch_to_tsquery` first — AND-by-default, so it stays precise and its candidate set
stays small — and broadens to an OR over the query's *rarest* terms only when the precise form
matches nothing. Broadening by default measurably hurts: the vector leg already supplies recall,
and a keyword leg returning many loosely-matched chunks crowds out the one the vector leg ranked
correctly.

`VectorStoreQueryMode.HYBRID` is deliberately **not** used. It ignores `alpha` and concatenates
cosine scores with raw `ts_rank` values without normalising either, which would silently destroy
the adaptive alpha. Fusion min-max normalises each leg independently, so only the ordering within
a leg matters, not its scale.

Filters are still enforced post-fusion, but the reason has changed: the sparse leg *can* filter in
SQL (`BM25Retriever` could not), so the post-fusion pass is now a backstop rather than the only
line of defence against a leg re-admitting nodes outside the requested project scope.

Pass `with_trace=True` to get a **provenance trace** alongside the results: which legs actually
ran, the effective alpha, whether resource pressure forced a keyword-only fallback, the embedding
model and dimensions, and whether reranking applied. Under low free VRAM retrieval degrades to
keyword-only by design; the trace is how a caller tells a degraded answer from a bad one. The
`search_knowledge_base` tool renders it as a banner **before** the passages, because callers
truncate tool output and a clipped degradation notice is worse than none.

### Ingest

Per-format dispatch in `get_documents_from_file()`: **Docling** for `.pdf`/`.docx`/`.pptx`
(reading order, section headers, page numbers and bounding boxes), heading-aware sectioning for
markdown, and `EnhancedFileProcessor` for the rest: spreadsheets, images, EPUB books, mailboxes
(`.mbox`), Jupyter notebooks and HWP files, plus the three Docling formats whenever Docling returns
`None`. Slides, book files, messages and cells each become a document of their own. A document no
reader can open is not indexed as raw text; the document's row says why it could not be read.

Docling's PDF pipeline needs a layout model and a table-structure model. They are read only from
this machine: Install in Settings > Knowledge puts them in the Hugging Face cache, and
`docling_loader` hands every converter an artifacts folder linking to them, so building a
converter never asks huggingface.co anything. Without them Docling skips a PDF with the reason
logged, and the next reader in the chain (the EnhancedFileProcessor adapter) indexes it as flat
text, without sections or page numbers. DOCX and PPTX need no models.

Docling's own OCR stage is switched **off** in the pipeline options: left on, it runs on every PDF
page by default and resolves its own model files. Scanned pages are read by
`backend/utils/page_ocr.py` instead: RapidOCR on ONNX Runtime, on the CPU, with the three model
files that ship inside the `rapidocr` wheel passed by path, so nothing is downloaded. A PDF with no
text layer on any page goes straight to OCR, whether or not the Docling models are installed; in a
mixed PDF only the pages Docling found no text on are read. OCR pages carry
`extraction_method: "ocr"` and `text_quality: "ocr"`, and the knowledge tools mark their passages
`OCR` with a note to check figures against the original. `GUAARDVARK_PDF_OCR=false` turns it off.

Chunks carry their source, section breadcrumb and page so a retrieved passage can cite itself, and
`backend/utils/contextual_prepender.py` writes that context into the embedded text as well
(Anthropic's Contextual Retrieval). Carried metadata is excluded from the embed/LLM metadata budget
— LlamaIndex counts metadata against chunk size, and a long path plus a breadcrumb will otherwise
overrun the smallest hierarchical tier and silently drop the document to a fallback splitter.

Only **leaf** nodes are indexed. `HierarchicalNodeParser` emits every tier and a parent repeats its
children's text verbatim, so indexing all tiers embeds the same prose two or three times and lets
one query match both a parent and its own child. `GUAARDVARK_INDEX_LEAF_NODES_ONLY=false` restores
the old behavior.

**One entry point.** `add_file_to_index()` is the pipeline; `add_file_to_index_by_id()` is the same
thing for callers that cannot hold an ORM object (the Celery worker avoids Flask by design).
`add_text_to_index()` is for synthetic text with no file behind it — a repository summary, a client
profile — and takes `replace_where=[...]` naming the metadata keys that identify the caller's
content, so re-running a producer replaces its previous output instead of leaving a stale copy to
compete with the current one at query time.

Three things keep ingest cheap, and all three are easy to undo without noticing:

- **Metadata is excluded from the embed budget on the *document*, before splitting.** LlamaIndex
  sizes each chunk as `chunk_size - len(metadata)` and reads that from the document being split,
  not from the nodes coming out — so excluding keys afterwards fixes what is embedded but not what
  is *counted*, and a document carrying a long path plus tags loses most of its chunk to metadata
  it was never going to embed.
- **`original_text` is excluded too.** `contextual_prepender` stashes each chunk's pre-prefix text
  in metadata so citations can quote the document rather than the breadcrumb. Metadata is
  concatenated ahead of the chunk before embedding, so leaving that key in the budget embeds every
  chunk twice — once as its text, once as its own metadata.
- **`gc.collect()` is amortised, not per document.** A full collection in this process walks
  LlamaIndex, torch and a resident model: ~250 ms, which on a small file exceeds parsing, chunking
  and embedding combined. `GUAARDVARK_INDEX_GC_EVERY` (default 25) controls it. A micro-benchmark
  in a fresh interpreter reports ~4 ms, so the cost is invisible unless measured in place.

### Profiles and corpus summaries

An **index profile** is a named projection of the corpus — chunking strategy, embedding model and
retrieval defaults — managed in `backend/services/index_profiles.py` and toggled in Settings. The
`Document` table is the single source of truth; profiles are derived projections, so deletion
happens once at the registry rather than being mirrored across stores. Profile parameters sit below
an autoresearch experiment and below an explicit caller request in the precedence chain.

**RAPTOR** (`backend/services/raptor_service.py`) recursively clusters chunks and writes LLM
summaries, inserted into the same index as ordinary nodes. Top-k retrieval answers "where is X
stated" but not "what are the recurring themes"; because the summaries live in the same index, a
broad question retrieves them and a specific one retrieves leaves, with no routing logic. It is an
explicit operation — one LLM call per cluster per level — never a side effect of ingest.

## Configuration

All paths resolve through `backend/config.py` — **never hardcode paths.** `GUAARDVARK_ROOT` anchors everything; storage/upload/output/cache/log/backup dirs are derived (`data/`, `logs/`, `backups/`) and overridable via `GUAARDVARK_*` env vars. Secrets and `DATABASE_URL` come from the repo-root `.env`. `GUAARDVARK_MODE` selects runtime mode (`default` / `test`).

## Safety-critical systems

These have real teeth — understand them before touching agent/self-improvement/outreach code:

- **Codebase lock.** `killswitch.sh` and the `codebase_locked` / `self_improvement_enabled` rows in `system_settings` (plus the `data/.codebase_lock` lockfile) gate whether the self-improvement engine may modify code. Self-improvement runs test → agent fix → verify, optionally behind an "Uncle Claude" (Anthropic API) guardian review and a Pending Fixes approval queue.
- **Outreach** (`backend/tasks/social_outreach_tasks.py`, `backend/tools/outreach_tools.py`) is **always supervised** — drafts queue and nothing posts without explicit approval; there is no switch to turn that off. What may happen after an approval is declared per platform in `backend/services/social_outreach/platforms.py`: approved drafts for browser-posted platforms (Reddit, YouTube, Facebook) are a queue the one-minute tick works, one post at a time inside the cadence limits (`watched_post.py`); X and LinkedIn are refused (a person's own LinkedIn posts go through the official-API Connections provider and the Outreach page instead). Per-platform cadence limits, a JSONL audit trail, persona enforcement, and a global kill switch all apply. Operator identity is config-driven (do not hardcode a person — see commit history).
- **MCP default-deny** (above) is the boundary for what external clients can invoke.
- **Outbound paths** are declared in `scripts/inbound_guard/egress.json`, the one file a reviewer, a firewall rule set or a network monitor reads to learn where Guaardvark may connect. Top level: `version` (1), `_doc`, `network_access` (the setting, the environment variable that pins it and its three modes: the master setting above every switch) and `paths`. Each path has `id`, `title`, `hosts`, `switch` and `sends`, and `any_host: true` when a person chooses the destination (a URL, a configured server), in which case `hosts` lists only the fixed ones. A host is a lower-case DNS name, never an address; `*.name` covers every name below `name` and not `name` itself; matching ignores case, a trailing dot and a port. A reader matches the name a connection was made under (TLS SNI, HTTP Host, the DNS answer), not a reverse lookup of the address. `switch` holds one key: `person` (runs only when someone starts it), `setting` or `system_setting` (on for true, 1, yes or on), `setting_equals` or `system_setting_equals` (a key and the value that switches it on), `setting_nonempty`, `env` (set and not blank), `env_not_loopback` (a URL whose host is another machine), `connection`, `check` (one of `OUTBOUND_CHECKS` in `backend/services/inbound_guard_posture.py`) or `all` (every part on). A reader ignores keys it does not know and treats a switch it cannot read as unknown, not off; `version` changes only when an existing key changes meaning. `backend/tests/test_egress_contract.py` pins all of this, with how Network Access places an address (`backend/utils/network_access.py`) and the order of an outbound decision: Network Access first, then every policy an extension registered (`backend/utils/outbound_policy.py`), any refusal wins, and a policy that fails refuses.

## Conventions

- Commit messages: conventional format `type(scope): description` (`feat`, `fix`, `refactor`, `style`, `docs`, `test`, `chore`).
- Python: type hints where surrounding code uses them; imports grouped stdlib / third-party / local; paths via `backend.config`.
- React: functional components + hooks; MUI v9 for UI; Zustand for global state, Context for layout.
- Keep changes focused and match surrounding style; one concern per PR.
