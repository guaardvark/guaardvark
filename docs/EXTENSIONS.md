# Extensions and profiles

Guaardvark is one code base with two ways to change its shape without forking it:

- a **profile** decides what is on by default, what the sidebar lists and where the app lands — `workstation` (everything), `creator` (the media workflow), or one an extension ships;
- an **extension** adds a vertical — its own API, models, background tasks, pages, theme, profile and optional sidecar — from one folder that core loads through fixed hook points. Core never names it, so syncing upstream never conflicts.

## Profiles

Select with `GUAARDVARK_PROFILE=<name>` in `.env` or `./start.sh --profile <name>`; the first start asks, and Settings → Product Profile switches later (applies on restart, because feature flags are read at boot). Unset means `workstation`, which sets nothing at all.

Two rules hold everywhere. **An explicit value always wins**: a profile is applied with `setdefault`, so a key already in `.env`, a `start.sh` flag, a plugin toggle or a DB setting overrides it. **Hidden means unlisted, never removed**: every route, API and test stays live; the profile decides what the sidebar lists and where `/` lands.

A profile is a JSON file — `backend/profiles/<name>.json` or `extensions/<id>/profile.json`:

| key | effect |
|---|---|
| `env` | environment defaults (`GUAARDVARK_AGENT_BRAIN`, `GUAARDVARK_MCP_ENABLED`, …) |
| `plugins` | overrides `plugin.json` `default_enabled`; a user's toggle still wins |
| `startup` | `start.sh` steps to skip (`voice_check`, `bootstrap_models`) |
| `nav.hidden` | sidebar items unlisted |
| `landing_route` | what `/` opens |
| `chat_surfaces` | pages that are chat surfaces themselves (no floating chat) |
| `brand` | `app_name`, `tagline`, `theme` fallbacks below the DB branding setting |
| `default_models` | `chat` / `embed` model tags |

`python backend/profiles/__main__.py show creator` prints a resolved profile; `export --shell` prints what `start.sh` applies. Full schema: `backend/profiles/README.md`.

## Extensions

Copy `extensions/_template/` to `extensions/<id>/` (lowercase, digits, underscore — the folder name is the id; it may be a symlink to a checkout elsewhere). Every file is optional except `extension.json`. Client folders are never committed to this repository: `extensions/.gitignore` keeps them out without naming them. One extension ships with the product and is tracked: `extensions/citizen_cane/`, the cut engine behind the Long Take page's Cut card (styles as data, an arranger, a renderer and a Shotcut project writer; see its README).

```
extensions/<id>/
  extension.json      name, version, beat entries, url_prefixes, system_deps, phone_safe_writes
  api/*.py            Flask blueprints — auto-discovered as extensions.<id>.api
  models.py           SQLAlchemy models on the core db, imported before create_all()
  tasks/*.py          Celery tasks; schedules come from extension.json "beat"
  migrations.py       ADD_COLUMNS = [(table, column, ddl)] + optional migrate(db)
  seed.py             seed(app), idempotent, run once per version
  bundles/            rule / lesson bundles for `flask load-rules` / `load-lessons`
  profile.json        the distribution profile
  inbound_guard.py    register(registry): add checks to the inbound guard, hear its verdicts
  outbound_policy.py  register(registry): refuse a connection the update check is about to open
  plugin/plugin.json  an optional sidecar service, discovered like plugins/
  frontend/index.jsx  what the vertical adds to the UI
  requirements.txt    pip deps (not yet installed automatically)
  tests/              collected by pytest
```

### Backend

Models may reference core tables by name (`db.ForeignKey("documents.id")`); core models never reference an extension's, so an extension can be removed cleanly. `ADD_COLUMNS` entries run only when the column is missing, so plain `ALTER TABLE t ADD COLUMN c TYPE` is enough on every database. Task types of the vertical's own are registered with `backend.services.task_handler_registry.register_task_handler(type, fn)` at import time instead of editing the unified task executor. Chat-time awareness uses the existing `context_providers` and `knowledge_sources` registries. Video models an extension brings are declared in `media_models.py`: its `register()` calls `video_model_registry.register_video_model(id, entry)` (the same entry shape core uses, with the capability keys the Video Generator, `generate_video` and Film Crew read) and `register_family_spec(family, spec)` when the extension also ships a workflow builder for a new family. Entries are verified on registration and a broken one is logged by id.

An extension that watches the machine can join the inbound guard (`scripts/check_inbound.py`) through `inbound_guard.py`: `register(registry)` gets `registry.scanner(name, fn)`, where `fn(changes, context)` returns extra `registry.Finding`s for every scan (it may add findings, never remove them, and a failure is recorded on the verdict, not raised), and `registry.listener(name, fn)`, called on a background thread with every verdict and every change that lands. Both run in the backend and in Celery workers.

An extension can hold outbound connections to a rule of its own through `outbound_policy.py`: `register(registry)` gets `registry.policy(name, fn)`, where `fn(request)` reads `request.host`, `port`, `scheme` and `purpose` and returns nothing to allow or a sentence saying why not (`backend/utils/outbound_policy.py`). Network Access answers first and no policy can overrule it; then every registered policy is asked in name order, the first refusal wins, and a policy that raises refuses. Today one path asks: Check for updates (`api.github.com` and `github.com`, purpose `update-check`). Every other outbound path asks Network Access alone, so a policy is not yet an allow-list for the whole product. Policies are registered in the backend process. The outbound paths themselves, and how a host is matched against them, are declared in `scripts/inbound_guard/egress.json` (schema in `docs/ARCHITECTURE.md`).

Failures are loud and contained: a broken extension is reported by id in the log and on `GET /api/settings/profile` (under `extensions`, one entry per stage: `models`, `media_models`, `blueprints`, `inbound_guard`, `outbound_policy`, `plugin`, `migrations`, `seed`), every other extension still loads, and a declared `url_prefixes` entry with no mounted route is an error at startup — a blueprint import failure must never become a clean-looking 404. An `extension.json` that is not a JSON object skips that extension only.

### What core holds an extension to

Names are first come, first served, and core comes first. A declared `url_prefixes` entry counts as mounted only when one of the extension's own routes sits under it, so a prefix core also serves cannot hide a blueprint that failed to import. A blueprint name must be unique in the whole app: one that is already registered is refused, reported, and none of its routes are mounted. A route identical to one core serves never replaces core's. A `beat` key that is already scheduled keeps its existing entry. A sidecar whose plugin id is already registered (by `plugins/` or by an earlier extension) is refused and the first holder keeps the id.

Every route of an extension sits behind the same two gates as core's: Network Access refuses other devices according to its mode, and a write sent by a page of another site is refused. `GET` and `HEAD` must change nothing. The key guard (`backend/utils/auth_guard.py`) lists core paths only, so with Network Access on Local network a device on the LAN reaches an extension's routes without the key. A route that must answer this machine only (one that opens a microphone or a camera, or changes what may run) asks for itself, before doing anything else: `auth_guard.request_is_from_this_machine()`, or `auth_guard.caller_is_authorized()` for the rule core's own protected routes apply (this machine, the key once one is set, and local devices while Trust local network is on). Both judge a device behind the local web proxy by the address the proxy reports.

A phone paired through Remote Access may read an extension's routes, and its writes under the extension's `url_prefixes` are held unless `extension.json` lists them under `phone_safe_writes`, one `"METHOD /path/<param>"` per line as the route is declared. A line outside the extension's own prefixes counts for nothing.

### Sidecar

`plugin/plugin.json` is read like a plugin's in `plugins/`. Give it an `id` (without one the id is the folder name, which here is `plugin`), `name`, `version`, `type` (`service` for a process with a port), `category`, `port`, `vram_estimate_mb`, `endpoints.health` (default `/health`, must answer 200 once the service is up) and, under `config`, `service_url`, `timeout`, `start_timeout` when a first start installs things, and `default_enabled` and `default_auto_start` (leave both false for anything that opens a device). The service is started and stopped only by `bash scripts/start.sh` and `bash scripts/stop.sh`, run from the `plugin/` folder through the plugin runner; after `start.sh` exits 0, core waits for the health path for as long as `config.timeout` allows. The manifest is never written: on and off are this machine's state under `data/`, settings changed in the UI go to `data/plugin_config.json`, and a per-install override (another port) goes in an untracked `plugin/plugin.local.json`. Starting, stopping and configuring it are core's `/api/plugins/<id>/...` routes, guarded by core's rules.

A sidecar's HTTP server refuses a request whose Host header is not one of this machine's names, as every server core starts does (`backend/utils/host_check.py`, which `backend/utils/sidecar_guard.py` loads for a server that lives in this checkout). A page whose DNS name was pointed at 127.0.0.1 otherwise reaches the port as its own origin, reads every reply and sends any header. A sidecar that also runs outside Guaardvark carries the check itself.

### Frontend

`frontend/index.jsx` default-exports what the vertical adds; every key is optional:

```js
export default {
  routes:       [{ path: "/acme", element: <AcmeHome /> }],      // ahead of the catch-all
  navGroups:    [{ label: "Acme", items: [{ text, icon, path }] }], // ahead of the brand's groups
  themes:       { acme: { label, description, previewGradient, theme } },
  pageContext:  { routeMap: { "/acme": { page: "Acme", entityType: null } }, paramRoutes: [] },
  chatSurfaces: ["/acme/brain*"],
  storeSlice:   { state: (set) => ({ acmeSite: null, setAcmeSite: (v) => set({ acmeSite: v }) }), partialize: ["acmeSite"] },
  layout:       { header: AcmeHeaderBar },     // rendered above every page
  logo:         AcmeLogo,
  landingRoute: "/acme",
  cards:        [{ id: "orders", title: "Orders", component: OrdersCard, w: 2, h: 1 }], // on the Dashboard
  voiceSettings: [{ id: "team", label: "Voice Team", component: VoiceTeamSettings }], // a tab of Voice Settings
};
```

A `voiceSettings` entry adds a tab to the Voice Settings dialog (Settings → Chat → Voice chat), so an extension's voice settings sit with the app's own. `component` receives `showMessage`, and `/settings#settings-voice-<id>` opens the dialog on that tab.

A `cards` entry adds a card to the Dashboard. `component` receives the same props as a core card (`id`, `cardColor`, `onCardColorChange`, `isMinimized`, `onToggleMinimize`, `contextMenuActions`, `onHideCard`) and passes them to the shared frame, so it drags, resizes, minimizes, takes a color and hides like every other card:

```jsx
import DashboardCardWrapper from "@/components/dashboard/DashboardCardWrapper";

const OrdersCard = React.forwardRef((props, ref) => (
  <DashboardCardWrapper ref={ref} title="Orders" route="/acme/orders" {...props}>
    {/* what the card shows */}
  </DashboardCardWrapper>
));
```

`w` and `h` are in default-card units. The card's id is prefixed with the extension's id. It arrives under the core cards on a default layout, and in a new row along the top of a layout someone has already arranged.

Import core through the `@` alias (`@/api/apiClient`, `@/components/layout/PageLayout`, `@/theme/createTheme`) and lazy-import pages. The extension uses core's dependencies; a package core does not ship has to be added to `frontend/package.json`.

### Running

Presence is intent: every folder with `extension.json` loads. `GUAARDVARK_EXTENSIONS=a,b` restricts to a list. `pytest extensions/<id>/tests` runs the extension's tests with the same bootstrap as core's; `npx vitest run ../extensions/<id>/frontend` the frontend's.
