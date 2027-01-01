# Extensions

A client vertical — a distribution of Guaardvark for one trade or one customer — lives here as `extensions/<id>/`, one folder, and never edits a core file. Core loads it through fixed hook points; a downstream sync produces no conflicts.
One extension here ships with the product: `citizen_cane/`, the cut engine behind the Long Take page's Cut card. It is tracked, travels with syncs and code releases, and is the working example of an extension with a sidecar.


Copy `_template/` to start. The folder name is the extension id (lowercase, digits, underscore). Underscore folders are templates and never load. Presence is intent: every folder with `extension.json` loads; `GUAARDVARK_EXTENSIONS=a,b` in `.env` restricts to a list.

```
extensions/<id>/
  extension.json      name, version, beat entries, url_prefixes, system_deps, phone_safe_writes, studio_only (left out of the Chat install)
  api/*.py            Flask blueprints, auto-discovered (package extensions.<id>.api)
  models.py           SQLAlchemy models on the core db, imported before create_all()
  tasks/*.py          Celery tasks, imported for registration; beat comes from the manifest
  migrations.py       ADD_COLUMNS = [(table, column, ddl)]; optional migrate(db)
  seed.py             seed(app) — idempotent, run once per version
  bundles/            rule / lesson bundles for `flask load-rules` / `load-lessons`
  profile.json        the distribution profile (backend/profiles/README.md)
  plugin/plugin.json  an optional sidecar, discovered like plugins/
  frontend/index.jsx  routes, nav groups, themes, page context, chat surfaces
  requirements.txt    pip deps; system packages go in extension.json system_deps
  tests/              collected by pytest (testpaths includes extensions/)
```

What core guarantees:

- A broken extension is reported by id (log and `/api/settings/profile`) and every other extension still loads. Declared `url_prefixes` that none of the extension's own routes are mounted under are an error at startup — a blueprint import failure must not become a clean-looking 404.
- `ADD_COLUMNS` is applied only when the column is missing, so plain `ALTER TABLE t ADD COLUMN c TYPE` is enough and works on every database.
- Nothing here is loaded when `GUAARDVARK_EXTENSIONS` names other extensions.

What core refuses, and reports the same way: a blueprint name, a sidecar plugin id or a `beat` key that is already taken. Whoever registered first keeps it, core's own first of all, and a route identical to one core serves never replaces it.

Every extension route sits behind Network Access and the cross-site guard like core's. The key guard lists core paths only, so a route that must answer this machine only checks `auth_guard.request_is_from_this_machine()` itself. More in `docs/EXTENSIONS.md`.

Under Docker, `docker-compose.yml` mounts this folder into the backend container read-only, so the loader binds an extension without writing into it. The backend part loads; the web UI image is built without extension pages.

What it does not do (yet): install an extension's npm packages, which are declared and reported, not installed (apt packages in `system_deps` are installed by `start.sh` with its one password prompt); start an extension's sidecar from `start.sh`'s boot pass (start it from the Plugins page or the API).
