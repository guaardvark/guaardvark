---
name: desktop
description: >-
  Play, pause, skip and set the volume of music on the machine that runs Guaardvark, and, only where the owner has switched it on, see and drive the screen of Guaardvark's agent display: screenshots, clicks, typing, hotkeys, launching and focusing apps, the clipboard, or a whole task handed to Guaardvark's screen agent. Use when the user says play some music, pause, next track, turn it down, what is playing, or asks the agent to click through an app or web page on the Guaardvark machine.
---

# The media player and desktop control with Guaardvark (MCP tools)

These tools act on the machine that runs the Guaardvark server, which may not be the machine the user is typing on. Say which machine when it could be unclear. Linux only.

## Music: offered on every install

| tool | use |
|---|---|
| `media_play` | plays local files in VLC. `query` words must each appear in a file's name or its folder's name; `query: "music"` plays the whole music folder shuffled; `directory` plays a folder the user names; `shuffle`. With neither, it resumes the current player. No match is an error: say so and ask for other words or a folder |
| `media_control` | `action`: `play`, `pause`, `stop`, `next`, `previous`, `toggle`. Works on any MPRIS2 player, such as VLC or Spotify. Optional `player` |
| `media_volume` | the system volume, for every application. Omit `level` to read it; set it as text: `"50"`, `"+10"`, `"-10"`, `"mute"`, `"unmute"`. Send a string, not a number: `"-10"`, never `-10`. "A bit" is a step of 10 |
| `media_status` | what is playing: player, status, title, artist, album, length |

The music folder is the one set in Settings (`~/Music` by default). When several players are open and none was named, `media_control` and `media_status` list them and ask which; pass that name as `player`. Starting new music replaces the VLC that Guaardvark started before and leaves players the user opened alone.

## Screen, keyboard, mouse, apps, clipboard: off by default

`gui_screenshot`, `gui_click`, `gui_type`, `gui_hotkey`, `gui_locate_image`, `app_launch`, `app_focus`, `app_list`, `clipboard_get` and `clipboard_set` are not offered to MCP clients on a stock install. If they are missing from your tool list, that is the setting working. Tell the user what switches it on and let them decide:

1. The owner lists the tools under `server.tools.allow` in `data/config/mcp.json` in the checkout.
2. `GUAARDVARK_GUI_AUTOMATION=true` enables the mouse, keyboard and screenshot tools, and `GUAARDVARK_DESKTOP_AUTOMATION=true` enables app launching, in the environment the backend starts with.
3. The backend and the MCP client are restarted by the user.

Do not edit `mcp.json`, set those variables (in a shell, a script or an env file) or restart anything yourself. This gives an agent the keyboard of a real machine; it is the owner's call.

When the tools are present:

- Look before acting. `gui_screenshot` first, act on what it shows, then `gui_screenshot` again to confirm the result. Never click from remembered coordinates.
- `app_launch` takes `app_name` (`firefox`), starts only apps on the server's allow-list (a refusal names it) and reports the display it launched on. `app_list` shows what is running; `app_focus` brings a window forward by title or process name.
- `gui_type` types into whatever has focus. Confirm the focused field in a screenshot before typing, and never type a password, a key or a card number.
- `gui_hotkey` takes keys as a list: `["ctrl", "l"]`.
- `clipboard_get` reads whatever the user last copied. Read it only when the task needs it, and do not repeat its contents back unasked.

## Hand a whole task to the screen agent: `agent_task_execute`

Offered only when the owner switched on **Run agent screen tasks** under Settings → Agents → Outside agents (`GET /api/settings/outside_agents` shows it). If it is not in your list, the switch is off: say so and do not turn it on yourself.

- `task`: the job in plain words, with the app or page and what counts as done ("open the Jobs page and read the first row"). Guaardvark's own screen agent looks at the agent display and works the mouse and keyboard until the task is done or it gives up.
- The call returns a job id (`tooljob_...`) at once. Poll `get_generation_status(batch_id=...)`: `done` carries what the agent reports, `failed` carries why. A task runs for minutes.
- One task at a time: a second one while the first runs is refused. Do not give it a task that buys, sends, posts, deletes or signs in; the rules below apply to a task you hand over as much as to a click you make.

Prefer this to a long chain of `gui_click` calls of your own: the screen agent sees every step, and the user can watch it in the Studio's Agent Screen.

## Rules

- One action, one check. A click that changed nothing is reported as that, not retried five times.
- Stop and ask before anything that buys, sends, posts or deletes. Screen control does not carry the user's approval for what is on the screen.
- Signing in is the user's to do. Open the page, stop at the sign-in form and hand over; do not type credentials even when the user offers them in chat.
- A task that needs many steps on a web page is better handed to the screen agent (`agent_task_execute`, where allowed) or done in the Studio's own agent, which the user can watch.
