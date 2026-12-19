---
name: extensions
description: >-
  Install a catalogued Guaardvark extension in one step (such as Mr. McBeak, the voice team), see which extensions and which product profile an install is running, and explain what an extension adds. Use when the user asks to install or get an extension or add-on, asks what extensions exist or are loaded, why an extension's page is missing, or what profile the app is in.
---

# Extensions and profiles in Guaardvark

`B=${GUAARDVARK_URL:-http://localhost:5000}`. An extension lives in its own repository and adds a vertical to Guaardvark from one folder under `extensions/`: its own pages, routes, tasks and sometimes a plugin. A profile decides what is on by default and what the sidebar lists.

## What can be installed, and what is

- `GET $B/api/extensions/catalog` lists the extensions this Guaardvark knows how to install: `id`, `name`, `description`, `repo`, `download_gb`, the pinned `ref`, and `state` (`installed`, or where an install stands) with `missing_packages` and `warnings`. `guaardvark extensions list` prints the same.
- `GET $B/api/extensions/<id>/status` is one extension's state, and where its checkout is.
- `GET $B/api/settings/profile` reports the product profile (`workstation`, `creator`, or one an extension ships) and, under `extensions`, every extension folder that loaded, stage by stage (`models`, `blueprints`, `plugin`, `migrations`, `seed`, ...). An extension whose page is missing shows here with the stage that failed.

## Install one

```bash
curl -s -X POST $B/api/extensions/mcbeak/install
```

It answers 202 and works in the background: it downloads the repository at the catalog's pinned commit, runs the extension's own setup, and links it into `extensions/`. Follow it with `GET $B/api/extensions/<id>/status` (`state`, `step`, `error`); the install log's path is in the answer. `guaardvark extensions add <id>` does the same from a terminal.

- It downloads from the internet, so Network Access must allow it; while that is off the install answers 409. That is the user's switch.
- An install already running, or a refusal, answers 409 with the reason. Relay it.
- **The extension loads when Guaardvark next starts.** Tell the user a restart is needed to finish, and that the restart is theirs to do; do not restart the backend yourself.
- Some extensions need a system package (the catalog row lists `missing_packages`); Guaardvark's start script installs those with its one password prompt.

## Rules

- Installing runs another repository's setup script on the user's machine. State the extension's name, its repository, the download size and that a restart follows, and install on a clear yes.
- Only catalogued extensions install this way. When what the user wants is not in the catalog, say so and say what the catalog does hold; do not clone a repository into `extensions/` yourself, and do not go looking for one on the web unasked.
- Until the user has restarted, the extension's routes and pages do not exist. Stop there and say what comes next.
- An extension's own features belong to its skill when it has one (Mr. McBeak: the `voice-team` skill).
- Switching the product profile is a setting that applies on restart; it is the user's to change in Settings.
