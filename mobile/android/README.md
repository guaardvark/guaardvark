# Guaardvark Mobile (Android)

Guaardvark Mobile is a remote control for a Guaardvark machine: the computer that runs
Guaardvark's models, generators, documents and jobs. The phone runs no models and stores none;
everything stays on the machine. Every page of the web UI is reachable from the app's menu.

**At home and away.** On the same home network (Wi-Fi or wired) the app reaches the machine directly. To use it away from home, turn on Remote access in the machine's Settings and scan its QR code with the app: the phone then connects through Tailscale, nothing is opened to the internet, and the phone gets its own token that the machine can revoke. A machine added by address without the QR code works on the home network only.

## What is native and what opens the web UI

| In the app | How |
|---|---|
| Machines: add, list, switch, status (answers, latency, version, API key accepted, protected actions allowed, GPU) | Native |
| The API key for each machine: add, replace, remove | Native |
| App settings: theme, colours, language | Native |
| Chat: sessions (swipe to archive on this phone, press and hold to pick several and archive or delete them), history, new chat, model picker, streaming replies, stop, tool cards in plain words (raw parameters under Technical details) and approval cards, plan cards and `/plan`, pictures and documents as attachments, agent screenshots, pictures, videos and sounds in replies with the Media page's player and actions | Native |
| Approvals: publishes, outreach drafts, held code changes, always-approved chat tools | Native |
| Connections: publishing accounts, AI providers and MCP servers (add with OAuth, edit, test, remove), publishing on or off, public uploads and post without approval, the environment's credentials | Native |
| System Dashboard: service health, self-test, the service restart, progress jobs with stuck-job cleanup and entity indexing, failed tasks, the backend log, the Family Network | Native (the self-improvement log opens the native Self-Improvement screen; diagnostics and retrieval debug open the web UI) |
| Jobs and activity: running and finished jobs, live progress, cancel, retry for a failed video batch, follow a long job in the background | Native |
| Agent screen: the live view with pinch to zoom, the trainer's questions and guided steps | Native |
| System status: CPU, memory, GPU and services, and the kill switch | Native |
| Notifications: jobs finished or failed, approvals waiting, the agent needing you | Native (App settings) |
| Documents: folders, search, index status, open, save to the phone, share, index, delete, import from the phone | Native |
| Bulk Import: a folder or files from the phone into Files folders that mirror it, or a folder on the machine as a background job (preview, import and move with its confirmation), Into, links to a client, project or website, live status | Native |
| Projects: list, add, edit, delete; a project's documents with index, delete and upload | Native |
| Clients: list, sort, add, edit (contact details, logo, the RAG training fields), delete, link projects | Native |
| Social accounts: each platform's accounts with usage, rate limits and rules, test, edit, remove, publishing on or off | Native |
| Social posts: every publish with its status, filters, cancel, delete on platform, review in Approvals, write a new post, edit one that waits for approval | Native |
| Outreach: the kill switch and the stop on all public posting (with the page's confirmations), passes now or scheduled, the draft queue with edit, redraft, pre-flight, approve and reject, approved drafts, history, what you promote, new drafts with scout and LLM seeding | Native (snippets, citation, typing rhythm and infographics open the web UI) |
| WordPress sites: register, edit, test the connection, delete | Native |
| WordPress pages: pull, filter, process one or the queue, original and improved title, content, excerpt and SEO side by side | Native |
| Websites: list, add, edit (with the WordPress connection), delete, crawl, Google indexing (status, sync and submit, daily drip, submission log), crawled pages | Native (Schedule task opens the web UI) |
| Media: every picture, video and sound on the machine, playback, save to the phone, share; under every item, here and in Chat and on Home, the same actions: Adjust (its create screen with the prompt filled in), Retry (the same prompt again), Save, Share | Native |
| Self-Improvement: the switches and the codebase lock, the self-check with live progress and Cancel, pending fixes (review, approve, reject, apply with the screen lock, the bulk actions), the changes Guaardvark made to itself with Revert, recent runs, code keeps | Native |
| Autoresearch: the overnight research run (mode, budget, start, stop, live progress), eval pairs, its settings and reset, runs with their report and ledger, promotions with activate and revert, experiments, code keeps | Native |
| System Map: the module map drawn for a phone (sections, overlays, search, pinch and pan), a module's detail and query, findings with plan fix, dispatch and dismiss, the code search index, rebuild, live tool activity | Native |
| Code Editor: the open tabs shared with the machine's editor, the library and the running checkout (read-only) to browse and search, a reader and editor with Save through the same routes and refusals, Run, Format, Debug and their output, search and replace, the chat actions | Native (the editor's chat card, the WordPress card, rename and new browser-kept files stay in the web UI) |
| CSV Gen: bulk CSV outputs, their rows, the merged CSV and XML saved or shared, retry of failed rows, delete, Clear All | Native |
| Share to Guaardvark from any app: text, links, pictures, video, audio and files, to a chat or to the documents | Native |
| Voice: hold any mic to talk, tap to talk or hands-free, replies spoken aloud, the voice settings; each utterance is transcribed by the machine as the web UI's are | Native |
| Notes: list, search, write, delete, reopen closed notes | Native |
| Plugins: turn each on or off, the GPU memory budget, cooldowns, the offer to restart Ollama | Native |
| Film Crew: follow a production, confirm casting, approve the storyboard (with the curator's flagged shots), redraw a shot, retry | Native; casting choices and new productions open the web UI |
| Music Video: follow a video live (stages, ETA, each cut), approve the plan's cost, cancel, keep or re-render a held cut, watch the finished video and any cut full screen, read the plan, revise, re-render, assemble again, rename, remove | Native; new videos, plan edits and storyboards open the web UI |
| Cast & LoRA: the cast library, new members with photos from the phone, a member's overview, voice, identity bible, training data, sample sheet, LoRA training and versions, LoRA import | Native; scheduling a training run opens the web UI |
| 3D: a textured 3D model from one picture (camera, phone or Media library) or a cast sample, followed while it is made; every model full screen to turn, zoom and see in clay, or stood in the room through the camera on phones with ARCore; the .glb saved or shared | Native |
| Swarm and Training: follow progress, cancel a running swarm or training job | Native; launching and datasets open the web UI |
| Quick-settings tiles and a home-screen widget for New chat, Voice and Create; an optional app lock | Native |
| Video Editor: projects, the media library, the bin, the master soundtrack, Plan with the Art Director and Director's Notes, Render and Quick Render, preview, save and share of the result; Video Text: pick a video, text, style, nine positions, render | Native |
| Agent Memory: search, filters and sort, add, edit, lessons' steps, restore, archive, mark wrong, delete, Merge Duplicate, Clear All | Native |
| Agents: each agent's state by group, edit (on or off, model, iteration limit, instructions), its tools, reset to default, copy id, test runs and the orchestrator's plan | Native |
| Agent Tools: every tool with search, sort, categories and schemas, and running one directly with its parameters | Native |
| MCP Servers: status, connect and disconnect, each server's tools and policies, add, edit, remove, reload config, recent calls, live every 15 s | Native |
| Rules & Prompts: all or learned rules, sort, create, edit, activate, duplicate, delete, target models, link to projects | Native |
| File Gen: batch CSV or XML generation with rule, project, website, client, competitor, model, items and content insert, Save as Task, and the single-file code generation | Native |
| Settings (the machine's): every section of the web page (General, Models, Chat, Generation, Knowledge, Agents, Sync, Access, Data, Danger, Developer, About) with its switches, choices, actions and confirmations, the summary strip, model switches followed live, backups, the API key | Native; the model managers, the Interconnector and inbound guard dialogs, and a few links open the web UI (PARITY.md) |
| Every other page of the web UI (Dashboard …), and the parts of native screens listed as web UI in PARITY.md | The machine's own web UI in the app, signed in with the saved key ; on a machine paired by QR code these pages say they open on the machine, because Remote Access forwards to the backend and does not carry the web UI |

[PARITY.md](PARITY.md) lists every page and exactly which of its parts are native.

Native screens use the web UI's own words (its translation files, all 12 languages) wherever the web UI has the string; strings only the app has are translated into the same 12 languages in `app/src/main/res/values-*/strings.xml`.

## Setup on your home network

1. **Find the machine's address.** On the machine, run `hostname -I` (Linux) and take the first
   address, for example `192.168.1.20`. Your router's device list shows it too. An IP address is
   the most reliable; a name such as `mybox.local` works only if the machine lists it.
2. **Add it in the app.** Open the app, tap *Add machine*, enter the address. The ports are
   Guaardvark's defaults (API 5000, web UI 5173); change them only if you changed them on the
   machine. Tap *Check*: the app reads the machine's version and what this phone may do there,
   then *Save*. On Android 17 and newer, allow access to devices on your local network when
   asked.
3. **Recommended: add an API key.** Without a key, chat, generation, documents and jobs work, but
   actions the machine protects (restarts, backups, code execution, the Interconnector and
   others; the app lists them) work only on the machine itself, or from this phone if Network
   access is on there. To use them from the phone, create a key in **Settings → Access** on the
   machine and enter it in the app (when adding the machine, or later in *Machine details*). The
   key is kept encrypted on the phone and never leaves it except to that machine.
4. **Set a screen lock on the phone** if you want to approve, from the phone, a tool that runs
   code or commands, an "always approve", a held code change, or use the kill switch: the app
   asks for your fingerprint, face or PIN first, and cannot do those without a screen lock.
5. **Notifications** (App settings): allow them, pick which kinds, and how often the app checks
   in the background. Checks happen only on Wi-Fi or Ethernet, and the app stops checking a
   machine that has not answered for hours, telling you once.
6. **Sharing into Guaardvark.** In any app, *Share* → *Guaardvark*, pick the machine and where it
   goes: a new or recent chat (the text lands in the message box and pictures are attached; you
   send it), or the documents, optionally a project's (files are uploaded and indexed on the
   machine; progress shows in a notification). The machine accepts files up to 100 MB.
7. **Saved files** go to *Pictures/Guaardvark*, *Movies/Guaardvark*, *Music/Guaardvark* or
   *Download/Guaardvark* on the phone, by kind; the phone's gallery and file manager show them.

Troubleshooting:

- *The machine does not answer*: check that Guaardvark is running, that the phone is on the same
  network (not mobile data), and that the address is current; a router may give the machine a
  new address after a restart.
- *Refused: this Guaardvark does not answer to the name …*: use the machine's IP address, or add
  the name on the machine as the message says.
- *The web UI's live updates stop after the machine got a new address*: the backend accepts the
  web UI's origin for the addresses it had when it started; restart Guaardvark on the machine.
  The app's native screens are not affected.
- *An upload is refused with the machine's message about the API key*: the machine protects
  changes to its files; add the key in *Machine details*, or turn on Network access on the
  machine (Settings → Access).

## Building

Requirements: JDK 17 or newer (21 tested), the Android SDK with platform `android-37.0` and
build-tools `37.0.0`, network access to Maven Central, Google's Maven and the Gradle plugin
portal. Put `sdk.dir=/path/to/android-sdk` in `mobile/android/local.properties` (not committed)
or set `ANDROID_HOME`.

```bash
cd mobile/android
./gradlew lint test assembleDebug          # APK: app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

The debug build is a separate app, `com.guaardvark.mobile.dev`, named "Guaardvark Dev" in the launcher, so it installs beside a released copy without touching its machines, keys or settings. Its pairing links use the scheme `guaardvark-dev://`, so a QR code read by the camera opens the released app; to pair the debug build from a computer, hand it the machine's link directly: `adb shell am start -n com.guaardvark.mobile.dev/com.guaardvark.mobile.pair.PairLinkActivity -a android.intent.action.VIEW -d '<guaardvark://pair?... link>'`.

### Releasing

Release builds are signed only when a properties file with `storeFile`, `storePassword`,
`keyAlias` and `keyPassword` is found: the path in the Gradle property
`guaardvarkUploadProperties` (set it in `~/.gradle/gradle.properties`) or in the environment
variable `GUAARDVARK_UPLOAD_PROPERTIES`, else an untracked `mobile/android/keystore.properties`.
A relative `storeFile` is next to that file. Keep the keystore and its passwords outside the
repository and never commit them.

```bash
./gradlew bundleRelease                    # AAB: app/build/outputs/bundle/release/app-release.aab
```

A release build's `versionCode` is the number of minutes since 2026-01-01 UTC, so each one is
newer than the last; `-PversionCode=<n>` pins it. `versionName` is set by hand in
`app/build.gradle.kts`. Debug and `minified` builds keep `versionCode` 1.

To create the upload key once: `tools/make_upload_key.sh [path]` makes a PKCS12 upload key outside the repository (default `~/.android-keys/guaardvark-mobile-upload.jks`) with a random password, writes `keystore.properties` (mode 600) and prints the certificate's SHA-256, which Play Console shows when you register or reset the upload key. Use Play App Signing, so Google keeps the key that signs what users install, and back up the keystore and `keystore.properties` together, outside this clone. A release build without signing properties is unsigned and says so in one line.

Before a bundle goes to Google Play:

1. Check it with `tools/check_release.py`, next to the last bundle that was uploaded. It stops on the wrong package or version, a missing signature, an unshrunk build, a permission that was added or removed, and code that grew by more than a tenth. It needs Google's [Android CLI](https://developer.android.com/tools/agents/android-cli) (`android`) and Python 3.
2. Install that same bundle on a phone and open it. The check reads the bundle and never runs it, so a crash at launch only shows here.

```bash
tools/check_release.py app/build/outputs/bundle/release/app-release.aab --previous last-uploaded.aab
```

Release builds are shrunk by R8 (code and resources; rules in `app/proguard-rules.pro`). To try the
shrunk app on a test phone before a release key exists, build the `minified` type: the release
build signed with the debug key, so it installs over a debug build and keeps its data.

```bash
./gradlew assembleMinified                 # APK: app/build/outputs/apk/minified/app-minified.apk
```

### Previews

The main screens have previews with the demo's sample data, each in dark, light, large text and German: `app/src/debug/kotlin/com/guaardvark/mobile/ui/preview/ScreenPreviews.kt`. Android Studio shows them beside the code, and the [Android CLI](https://developer.android.com/tools/agents/android-cli) renders them to PNG files without a phone or emulator:

```bash
android --no-metrics preview list :app
android --no-metrics preview render :app --fqn=com.guaardvark.mobile.ui.preview.ScreenPreviewsKt.HomePreview --daemon --output=app/build/previews
```

`--daemon` keeps the renderer running, so the next render is quicker; `android preview release` stops it, and also clears a failure it keeps repeating after the code is fixed. A preview has no machine to talk to, so Save and Share under a picture are missing there, and nothing in it can be tapped.

### Checking against a machine

The live check runs the app's network layer against a real machine and prints what came back:

```bash
GX_BASE_URL=http://192.168.1.20:5000 GX_API_KEY=… ./gradlew :app:liveCheck
```

`GX_API_KEY` is optional; `GX_UI_PORT` defaults to 5173. Without `GX_BASE_URL` it does nothing.
Checks that change the machine or use its GPU run only when asked: `GX_WRITE=1` (upload and
delete a file), `GX_AGENT_SCREEN=1` (start the agent's display), `GX_LIVE_RENDER=1` (one small
image, video and sound render, each followed to the end), `GX_VOICE=1` (the machine speaks a
sentence and the app sends it to `/api/voice/speech-to-text` to be transcribed).

## Developer documentation

| File | What it is |
|---|---|
| [API_CONTRACT.md](API_CONTRACT.md) | Every REST route, how auth_guard treats it, every Socket.IO event with its payload keys, and what each web UI page calls. Generated by `tools/extract_contract.py` (Python 3.12+, `--check` to see if it is stale). |
| [PARITY.md](PARITY.md) | Every web UI page, settings section and global component, and the native screen or WebView that covers it. |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Modules, network layer, storage, navigation, notifications, translations, risks. |
| `tools/make_fixtures.py` | Rewrites the refusal fixtures of the contract tests from the backend's own message strings. |
| `tools/make_materials.sh` | Compiles the two Filament materials of the room view with the `matc` of the pinned Filament version. |

## Dependencies

All pinned in `gradle/libs.versions.toml`. Licences: Apache-2.0 for AndroidX (Compose, Material 3,
Activity, AppCompat, Core, SplashScreen, Lifecycle, Navigation, Hilt Navigation, DataStore, Room, WebKit, Work,
Biometric, Media3, CameraX, androidx.test), Dagger/Hilt, Kotlin and kotlinx (coroutines, serialization), OkHttp,
Retrofit, Tink, Coil, Filament (with its glTF loader and utilities), ZXing core and Robolectric; the ARCore SDK under Google's own [terms](https://developers.google.com/ar/develop/terms); MIT for socket.io-client-java and its engine.io-client; EPL-1.0 for
JUnit 4 (tests only, not shipped); org.json comes with Android.
