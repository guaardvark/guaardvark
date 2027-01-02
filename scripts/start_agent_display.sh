#!/bin/bash
# Start the Agent Vision Control virtual display
# Usage: ./scripts/start_agent_display.sh [start|stop|status|restart]
#
# Environment variables:
#   GUAARDVARK_AGENT_BROWSER   - Browser to use: firefox|chromium|chrome (auto-detected if unset)
#   GUAARDVARK_AGENT_DISPLAY   - X display number (default: 99)
#   GUAARDVARK_AGENT_VNC_PORT  - VNC port (default: 5999)
#   GUAARDVARK_AGENT_RESOLUTION - Display resolution (default: 1280x960x24, 4:3)

GUAARDVARK_ROOT="${GUAARDVARK_ROOT:-$(dirname $(dirname $(readlink -f $0)))}"
# Exported so the display processes started here can be told apart from another
# install's (scripts/lib/proc_owner.sh reads it from their environment).
export GUAARDVARK_ROOT
# shellcheck source=scripts/lib/proc_owner.sh
. "$(dirname "$(readlink -f "$0")")/lib/proc_owner.sh"
DISPLAY_NUM="${GUAARDVARK_AGENT_DISPLAY:-99}"
# 1000x1000 matches Gemma4's internal coordinate grid (Google's box_2d normalizes
# to 1000; identity mapping — no scaling drift). A 2026-08-01 trial at 1280x960
# (4:3) REGRESSED servo aim live — clicks stopped landing (Firefox icon + search-
# field focus both missed), timing out a task that took 21s at 1000x1000. So while
# box_2d *should* scale as (coord/1000)*screen_size, Gemma's aim is empirically
# calibrated to the square and degrades off it. Reverted here.
# TODO (blocks widening): the 4:3 widen needs servo re-calibration on non-square
# first (or the DOM-grounded click path landing, so we stop depending on Gemma's
# box_2d for pixels). Re-open with the eye bake-off / qwen2.5vl calibration work.
RESOLUTION="${GUAARDVARK_AGENT_RESOLUTION:-1000x1000x24}"
VNC_PORT="${GUAARDVARK_AGENT_VNC_PORT:-5999}"
PID_DIR="$GUAARDVARK_ROOT/pids"
LOG_DIR="$GUAARDVARK_ROOT/logs"
DATA_DIR="$GUAARDVARK_ROOT/data/agent"

AGENT_FILES_DIR="$GUAARDVARK_ROOT/data/agent/files"
# Agent desktop dir (separate from user's ~/Desktop to avoid collision)
# Option B: ~/.agent_desktop/ for clean separation
AGENT_DESKTOP_DIR="$HOME/.agent_desktop"
# Wrapper that launches Firefox with --profile=<agent profile> and Wayland-X11
# env hygiene. Every Firefox launcher (desktop icon, panel, future tools) MUST
# go through this — invoking /usr/bin/firefox directly grabs the user's default
# profile and locks it, breaking the user's normal Firefox.
AGENT_FIREFOX_LAUNCHER="$GUAARDVARK_ROOT/scripts/agent_firefox_launch.sh"
mkdir -p "$PID_DIR" "$LOG_DIR" "$DATA_DIR" "$AGENT_FILES_DIR" "$AGENT_DESKTOP_DIR"

# ---------------------------------------------------------------------------
# Log filters — ISO timestamps + drop the spammy, repetitive lines.
#
# Both filters read stdin and write stdout, prefixing every kept line with
# [YYYY-MM-DD HH:MM:SS]. They mawk-compat (no GNU extensions beyond
# strftime, which mawk supports). fflush() each line so `tail -f` stays
# responsive instead of buffering 4KB chunks.
# ---------------------------------------------------------------------------

log_filter_xfce() {
    # Drops Gtk theme parser chatter, repeated portal activation failures,
    # and DejaDup noise. Keeps real session events.
    awk '
        /Gtk-WARNING.*Theme parser error/   { next }
        /Gtk-WARNING.*Not a valid image/    { next }
        /No property named/                  { next }
        /Activating service name=.org\.freedesktop\.portal\.Desktop./ { next }
        /Activated service .org\.freedesktop\.portal\.Desktop. failed/ { next }
        /\(org\.gnome\.DejaDup:/             { next }
        /A connection to the bus can.t be made/   { next }
        /Failed to fetch _NET_CURRENT_DESKTOP/  { next }
        /gpg-agent is already running/         { next }
        /Successfully activated service .org\.xfce\.Xfconf./ { next }
        /Activating service name=.org\.xfce\.Xfconf./ { next }
        { print strftime("[%Y-%m-%d %H:%M:%S]"), $0; fflush() }
    '
}

log_filter_x11vnc() {
    # x11vnc emits its own DD/MM/YYYY timestamp; strip it so our ISO stamp
    # is the only one. Then drop the per-frame stats and the well-known
    # XDAMAGE/Compiz warning quartet.
    awk '
        { sub(/^[0-9]{2}\/[0-9]{2}\/[0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2} /, "") }
        /^Enabling .* protocol extension for client/ { next }
        /^Sending rfbEncodingExtDesktopSize/         { next }
        /^Using .* encoding for client/              { next }
        /^rfbProcessClientNormalMessage: ignoring/   { next }
        /^client_set_net:/                            { next }
        /^client [0-9]+ network rate/                 { next }
        /^client [0-9]+ latency/                      { next }
        /^dt1:.*dt2:.*dt3:/                           { next }
        /^link_rate:/                                 { next }
        /^copy_tiles:/                                { next }
        /^created   ?xdamage object/                  { next }
        /^created selwin/                             { next }
        /^called initialize_xfixes/                   { next }
        /^XDAMAGE is not working well/                { next }
        /^Maybe an OpenGL app/                        { next }
        /^Use x11vnc -noxdamage/                      { next }
        /^To disable this check/                      { next }
        /^idle keyboard:/                             { next }
        /^[[:space:]]*$/                              { next }
        { print strftime("[%Y-%m-%d %H:%M:%S]"), $0; fflush() }
    '
}

# ---------------------------------------------------------------------------
# Desktop environment setup — XFCE on Xvfb
#
# What used to be a hodgepodge (openbox + tint2 + xsetroot wallpaper +
# pcmanfm --desktop for icons + a custom tkinter launcher) is now a single
# real XFCE session running on :99. Same display surface the user would
# see if they VNC'd into the box — vision models recognize a normal Ubuntu
# desktop instantly.
#
# Wallpaper, panel, desktop icons, app menu, file manager (Thunar), and
# right-click menu all come from XFCE itself. No more custom widgets.
# ---------------------------------------------------------------------------

seed_agent_desktop() {
    # Populate the agent's isolated desktop dir with starter folders the
    # vision model recognizes (Documents, Downloads, Pictures, Trash —
    # standard XDG names). Idempotent.
    mkdir -p "$AGENT_DESKTOP_DIR"/{Documents,Downloads,Pictures,"Outreach Drafts",Trash}

    # The files every agent desktop comes with: scripts/agent_starter_files mirrors
    # the desktop, so a file added there reaches the same folder here. A file the
    # agent or the person has changed is never overwritten; a missing one comes back.
    local starter="$GUAARDVARK_ROOT/scripts/agent_starter_files" rel
    if [ -d "$starter" ]; then
        (cd "$starter" && find . -type f -print0) | while IFS= read -r -d '' rel; do
            rel="${rel#./}"
            [ -e "$AGENT_DESKTOP_DIR/$rel" ] && continue
            mkdir -p "$(dirname "$AGENT_DESKTOP_DIR/$rel")" && cp "$starter/$rel" "$AGENT_DESKTOP_DIR/$rel" \
                || echo "  Could not add $rel to the agent desktop" >&2
        done
    fi

    # Firefox launcher icon. Without this, fresh clones boot to a desktop
    # with folder icons but no app launcher — and every prompt/recipe that
    # says "click the Firefox icon on the desktop" becomes priming for
    # hallucination. Created idempotently so existing installs stay put.
    if [ ! -f "$AGENT_DESKTOP_DIR/Firefox.desktop" ]; then
        cat > "$AGENT_DESKTOP_DIR/Firefox.desktop" << FIREFOXDESKTOP
[Desktop Entry]
Version=1.0
Name=Firefox
Exec=$AGENT_FIREFOX_LAUNCHER
Terminal=false
Type=Application
Icon=firefox
Categories=Network;WebBrowser;
FIREFOXDESKTOP
    fi
    # XFCE 4.18+ pops an "Untrusted application launcher" dialog unless the
    # file is executable AND its metadata::xfce-exe-checksum matches the
    # current SHA-256 of its contents. The Mark Executable button in that
    # dialog only does the chmod, not the checksum — so it keeps returning.
    # Set both here, every start, so the dialog stops appearing.
    chmod +x "$AGENT_DESKTOP_DIR/Firefox.desktop"
    if command -v gio >/dev/null 2>&1; then
        ff_sha=$(sha256sum "$AGENT_DESKTOP_DIR/Firefox.desktop" | awk '{print $1}')
        gio set "$AGENT_DESKTOP_DIR/Firefox.desktop" metadata::xfce-exe-checksum "$ff_sha" 2>/dev/null || true
    fi
}

seed_agent_panel_firefox() {
    # XFCE's default panel ships a "Web Browser" launcher whose Exec is
    # `exo-open --launch WebBrowser`. That dispatcher resolves to the system
    # /usr/share/applications/firefox.desktop, which calls plain `firefox` —
    # no --profile, no env hygiene — so the agent's bottom-bar Firefox icon
    # ends up grabbing the host user's default profile and locking it.
    # ("Firefox is already running, but is not responding" on the user side.)
    #
    # Sweep any panel launcher whose Exec matches that dispatcher and rewrite
    # it to call our wrapper directly. Idempotent — only patches files that
    # still have the broken Exec, leaves already-fixed ones alone.
    local panel_dir="$1/xfce4/panel"
    [ -d "$panel_dir" ] || return 0
    while IFS= read -r -d '' launcher; do
        if grep -q '^Exec=exo-open --launch WebBrowser' "$launcher"; then
            sed -i \
                -e "s|^Exec=exo-open --launch WebBrowser.*|Exec=$AGENT_FIREFOX_LAUNCHER|" \
                -e 's|^Icon=org.xfce.webbrowser$|Icon=firefox|' \
                -e 's|^Name=Web Browser$|Name=Firefox|' \
                -e 's|^Comment=Browse the web$|Comment=Open Firefox in the agent'"'"'s isolated profile|' \
                "$launcher"
        fi
    done < <(find "$panel_dir" -name '*.desktop' -print0 2>/dev/null)
}

write_agent_xdg_user_dirs() {
    # Drop a user-dirs.dirs into the agent's XDG_CONFIG_HOME so every
    # XDG-aware app (xfdesktop, Thunar, GTK file dialogs) points at the
    # agent's folders, not the user's real ones.
    local config_home="$1"
    mkdir -p "$config_home"
    cat > "$config_home/user-dirs.dirs" << XDGDIRS
# Generated by start_agent_display.sh — isolates the agent's standard
# folders from the user's. Edit AGENT_DESKTOP_DIR in the script if you
# want to relocate.
XDG_DESKTOP_DIR="$AGENT_DESKTOP_DIR"
XDG_DOCUMENTS_DIR="$AGENT_DESKTOP_DIR/Documents"
XDG_DOWNLOAD_DIR="$AGENT_DESKTOP_DIR/Downloads"
XDG_PICTURES_DIR="$AGENT_DESKTOP_DIR/Pictures"
XDG_MUSIC_DIR="$AGENT_DESKTOP_DIR"
XDG_VIDEOS_DIR="$AGENT_DESKTOP_DIR"
XDG_TEMPLATES_DIR="$AGENT_DESKTOP_DIR"
XDG_PUBLICSHARE_DIR="$AGENT_DESKTOP_DIR"
XDGDIRS
    chmod 644 "$config_home/user-dirs.dirs"

    # Also write user-dirs.locale to silence the GTK dialog that would
    # otherwise pop up offering to rename them.
    if [ ! -f "$config_home/user-dirs.locale" ]; then
        echo "en_US" > "$config_home/user-dirs.locale"
    fi
}

seed_xfconf_from_template() {
    # On a fresh CLIENT the agent's XDG_CONFIG_HOME has no xfconf files yet,
    # so xfdesktop boots to the stock XFCE wallpaper and the panel comes up
    # with the default mouse-shaped icon instead of the blue Guaardvark look.
    # Drop the canonical XMLs from scripts/xfce_template/xfconf/ into place
    # when missing. The Interconnector syncs scripts/ to every CLIENT, so
    # this is how the master's appearance reaches the rest of the fleet.
    #
    # Only seeds when the target is absent — if the user has tweaked the
    # wallpaper from XFCE settings, that customization sticks across boots.
    local channel_dir="$1/xfce4/xfconf/xfce-perchannel-xml"
    local template_dir="$GUAARDVARK_ROOT/scripts/xfce_template/xfconf"
    [ -d "$template_dir" ] || return 0
    mkdir -p "$channel_dir"
    for f in "$template_dir"/*.xml; do
        [ -f "$f" ] || continue
        local name=$(basename "$f")
        if [ ! -f "$channel_dir/$name" ]; then
            cp "$f" "$channel_dir/$name"
            chmod 644 "$channel_dir/$name"
            # Templates carry the literal token __AGENT_DESKTOP_DIR__ instead of
            # any one machine's home path — so the repo stays username-free and
            # every CLIENT resolves the wallpaper under its own $HOME. Substitute
            # at seed time (cp does no expansion).
            sed -i "s|__AGENT_DESKTOP_DIR__|$AGENT_DESKTOP_DIR|g" "$channel_dir/$name"
            echo "  Seeded $name from template"
        fi
    done
}

ensure_xfwm4_no_compositing() {
    # xfwm4 ships with use_compositing=true by default. On Xvfb (which only
    # has Mesa's software GLX, no real GPU), that compositor leaves visible
    # window trails / streaks behind moved or resized windows — DAMAGE events
    # fire but the unaccelerated compositor can't keep up, so unrepainted
    # regions stay on screen. The May 2026 servo screenshots showed stacked
    # ghost title bars across the desktop because of this.
    #
    # Flip compositing off. xfwm4 falls back to plain X drawing, which Xvfb
    # handles natively — no trails, no GL path involved.
    local channel_dir="$1/xfce4/xfconf/xfce-perchannel-xml"
    local channel_file="$channel_dir/xfwm4.xml"
    mkdir -p "$channel_dir"
    if [ ! -f "$channel_file" ]; then
        cat > "$channel_file" << 'XFWM4XML'
<?xml version="1.0" encoding="UTF-8"?>

<channel name="xfwm4" version="1.0">
  <property name="general" type="empty">
    <property name="use_compositing" type="bool" value="false"/>
  </property>
</channel>
XFWM4XML
        return 0
    fi
    if grep -q 'name="use_compositing"' "$channel_file"; then
        sed -i 's|<property name="use_compositing" type="bool" value="true"/>|<property name="use_compositing" type="bool" value="false"/>|' "$channel_file"
    else
        sed -i 's|</channel>|  <property name="general" type="empty">\n    <property name="use_compositing" type="bool" value="false"/>\n  </property>\n</channel>|' "$channel_file"
    fi
}

ensure_xfwm4_no_wheel_shortcuts() {
    # xfwm4 gives the wheel three jobs of its own: over a title bar it rolls
    # the window up to its title, over the desktop it switches workspace, and
    # with Alt held it zooms the whole desktop. A scroll that lands a few
    # pixels off the page then changes the desktop instead of the page, and
    # the screen looks broken. The agent has no use for any of them.
    local channel_file="$1/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml"
    [ -f "$channel_file" ] || return 0
    local name
    for name in mousewheel_rollup scroll_workspaces zoom_desktop; do
        if grep -q "name=\"$name\"" "$channel_file"; then
            sed -i "s|<property name=\"$name\" type=\"bool\" value=\"true\"/>|<property name=\"$name\" type=\"bool\" value=\"false\"/>|" "$channel_file"
        else
            sed -i "0,/<property name=\"general\" type=\"empty\">/s||<property name=\"general\" type=\"empty\">\n    <property name=\"$name\" type=\"bool\" value=\"false\"/>|" "$channel_file"
        fi
    done
}

seed_agent_autostart_overrides() {
    # /etc/xdg/autostart/*.desktop entries fire when xfce4-session starts.
    # Drop Hidden=true overrides into the agent's XDG_CONFIG_HOME/autostart/
    # with the same basename — XFCE merges the two and short-circuits the
    # system entry. Scoped to the agent's config dir, so the host GNOME
    # session is untouched.
    #
    # Targets are the autostart entries responsible for the dbus connection
    # leak documented in stop()/section 2b:
    #   geoclue-demo-agent              → geoclue-2.0/demos/agent
    #   tracker-miner-fs-3              → tracker-miner-fs (desktop-search indexer)
    #   localsearch-3                   → the same indexer under its newer name
    #   org.gnome.Evolution-alarm-notify → pulls evolution-source-registry,
    #                                      evolution-calendar-factory,
    #                                      evolution-addressbook-factory
    # and the ones that crash or pop dialogs on a virtual display. Each crash
    # leaves an apport report that the host desktop then shows as a popup:
    #   xiccd           → registers outputs with the system-wide colord, which
    #                     also holds the host's displays; segfaults at start
    #   light-locker    → aborts without a display-manager session
    #   update-notifier → a second update/crash notifier, drawing over the
    #                     screen the agent is working on
    #
    # Suppressing the autostart means the helpers never spawn — the kill
    # loop in section 2b stays as belt-and-suspenders for legacy sessions.
    local autostart_dir="$1/autostart"
    mkdir -p "$autostart_dir"
    for name in geoclue-demo-agent tracker-miner-fs-3 localsearch-3 org.gnome.Evolution-alarm-notify \
                xiccd light-locker update-notifier; do
        [ -f "/etc/xdg/autostart/$name.desktop" ] || continue
        cat > "$autostart_dir/$name.desktop" << OVERRIDE
[Desktop Entry]
Type=Application
Name=$name (disabled for agent display)
Hidden=true
NoDisplay=true
X-GNOME-Autostart-enabled=false
OVERRIDE
    done
}

seed_agent_dbus_service_overrides() {
    # The agent's session bus (spun up by dbus-run-session) reads service
    # files from XDG_DATA_HOME/dbus-1/services first, then XDG_DATA_DIRS,
    # then /usr/share. Dropping a service file with the same Name= here
    # overrides the system one for the agent's bus only.
    #
    # xdg-desktop-portal is D-Bus-activated (no autostart entry), triggered
    # by Firefox file dialogs and GTK apps that opt into portals. Pointing
    # its Exec at /bin/false makes activation fail benignly — Firefox falls
    # back to its native GtkFileChooser, Thunar likewise has non-portal
    # paths. No portal = no xdg-desktop-portal-gnome/gtk backend either.
    local services_dir="$1/dbus-1/services"
    mkdir -p "$services_dir"
    cat > "$services_dir/org.freedesktop.portal.Desktop.service" << 'PORTALOVERRIDE'
[D-BUS Service]
Name=org.freedesktop.portal.Desktop
Exec=/bin/false
PORTALOVERRIDE
}

ensure_xfdesktop_single_click() {
    # xfdesktop defaults to double-click-to-activate desktop icons. The
    # vision agent's servo sends a single click — XFCE treats it as a
    # "select" (subtle highlight, below the pixel-diff threshold), and
    # the see-think-act loop flags every icon launch as failed. Flipping
    # /desktop-icons/single-click=true lets one click fire the launcher.
    #
    # We write directly into the per-channel XML so the setting is in
    # place before xfconfd starts; doing it via xfconf-query would need
    # the agent's DBUS_SESSION_BUS_ADDRESS, which only exists after the
    # XFCE session is already running.
    local channel_dir="$1/xfce4/xfconf/xfce-perchannel-xml"
    local channel_file="$channel_dir/xfce4-desktop.xml"
    mkdir -p "$channel_dir"
    if [ ! -f "$channel_file" ]; then
        cat > "$channel_file" << 'XFCEDESKTOPXML'
<?xml version="1.0" encoding="UTF-8"?>

<channel name="xfce4-desktop" version="1.0">
  <property name="desktop-icons" type="empty">
    <property name="single-click" type="bool" value="true"/>
  </property>
</channel>
XFCEDESKTOPXML
        return 0
    fi
    if grep -q 'name="single-click"' "$channel_file"; then
        return 0
    fi
    if grep -q 'name="desktop-icons"' "$channel_file"; then
        sed -i 's|<property name="desktop-icons" type="empty">|<property name="desktop-icons" type="empty">\n    <property name="single-click" type="bool" value="true"/>|' "$channel_file"
    else
        sed -i 's|</channel>|  <property name="desktop-icons" type="empty">\n    <property name="single-click" type="bool" value="true"/>\n  </property>\n</channel>|' "$channel_file"
    fi
}

# seed_agent_desktop writes the trust checksum through the caller's session
# bus, i.e. the host's gvfsd-metadata. The XFCE session started below runs
# its own bus and its own gvfsd-metadata, which only learns of that write
# once the host daemon flushes to the on-disk database, minutes later. Until
# then every click on Firefox.desktop lands in the "Untrusted application
# launcher" dialog (seen 2026-09-21 on a fresh session, checksum on disk
# already matching). Re-apply it through the session's own bus so its
# daemon has the value at once.
#
# The bus alone is not enough: the gio client, not the daemon, picks the
# metadata store from its own XDG_DATA_HOME. The session has a private one,
# so a write made with the caller's XDG_DATA_HOME lands in a store Thunar
# never reads and the launcher stays untrusted. Use the session's value.
mark_launcher_trusted_in_session() {
    command -v gio >/dev/null 2>&1 || return 0
    local launcher="$AGENT_DESKTOP_DIR/Firefox.desktop"
    [ -f "$launcher" ] || return 0
    local bus="" data_home="" pid
    for _ in $(seq 1 20); do
        for pid in $(pgrep -x xfdesktop 2>/dev/null); do
            if grep -qaz "DISPLAY=:$DISPLAY_NUM" /proc/$pid/environ 2>/dev/null; then
                bus=$(tr '\0' '\n' < /proc/$pid/environ 2>/dev/null | sed -n 's/^DBUS_SESSION_BUS_ADDRESS=//p')
                data_home=$(tr '\0' '\n' < /proc/$pid/environ 2>/dev/null | sed -n 's/^XDG_DATA_HOME=//p')
                break 2
            fi
        done
        sleep 0.5
    done
    [ -n "$bus" ] || return 0
    local sha
    sha=$(sha256sum "$launcher" | awk '{print $1}')
    DBUS_SESSION_BUS_ADDRESS="$bus" XDG_DATA_HOME="${data_home:-${XDG_DATA_HOME:-$HOME/.local/share}}" \
        gio set "$launcher" metadata::xfce-exe-checksum "$sha" 2>/dev/null || true
}

start_xfce_session() {
    # Start an XFCE session on the virtual display via dbus-run-session,
    # which gives XFCE the per-session DBus it expects without a real
    # login manager (gdm3/lightdm). Works under Xvfb when the inherited
    # host-session env is scrubbed first.
    #
    # Why `env -i` here: a naive launch inherits DBUS_SESSION_BUS_ADDRESS,
    # XDG_SESSION_ID/TYPE, XDG_RUNTIME_DIR, etc. from the user's host GNOME
    # session — xfce4-session sees those and refuses to start with
    # "Another session manager is already running", and xfconfd dies fighting
    # for the org.xfce.Xfconf name on the wrong DBus. Clean slate fixes it.
    #
    # Why a dedicated XDG_RUNTIME_DIR: gvfs/at-spi/xdg-app-helper all want
    # to mount/socket under XDG_RUNTIME_DIR. Sharing /run/user/$UID with
    # the host session triggers `Permission denied` and partial brokenness.
    #
    # Why a dedicated XDG_CONFIG_HOME: xfconf, panel layout, and desktop
    # icon state live under XDG_CONFIG_HOME. Pointing it at an agent-only
    # dir means the agent's XFCE can't trample any future host XFCE config,
    # and vice versa. The agent's settings are also backed up cleanly with
    # the rest of data/agent/.
    local agent_config_home="$DATA_DIR/xfce_config"
    local agent_data_home="$DATA_DIR/data_home"
    # Run the panel-launcher patch every invocation, even on the early-return
    # path below: previous start_agent_display.sh runs (before this fix landed)
    # left bad Exec lines on disk, and a no-op restart should heal them.
    seed_agent_panel_firefox "$agent_config_home"

    # Same idempotent heal-on-every-invocation pattern for the dbus-leak
    # suppression files. Cheap, and lets older installs pick up the new
    # overrides without a rebuild.
    seed_agent_autostart_overrides "$agent_config_home"
    seed_agent_dbus_service_overrides "$agent_data_home"

    # Re-stamp the desktop launchers on EVERY invocation too, not just on cold
    # start. Mid-session edits to Firefox.desktop (e.g. icon swaps) change the
    # file's SHA-256 but leave the stored xfce-exe-checksum xattr pointing at
    # the old hash, which traps every click in XFCE 4.18+'s "Untrusted
    # application launcher" dialog. seed_agent_desktop is idempotent: it only
    # writes Firefox.desktop if missing, but always re-applies chmod +x and
    # gio set metadata::xfce-exe-checksum. Running it here heals stale trust
    # even when the XFCE session is already up and we early-return below.
    seed_agent_desktop

    if pgrep -f "xfce4-session" > /dev/null 2>&1; then
        # Only count it if it's on OUR display — host session is also xfce-shaped.
        for pid in $(pgrep -f "xfce4-session" 2>/dev/null); do
            if grep -qaz "DISPLAY=:$DISPLAY_NUM" /proc/$pid/environ 2>/dev/null; then
                echo "  XFCE session already running on :$DISPLAY_NUM (PID $pid)"
                mark_launcher_trusted_in_session
                return 0
            fi
        done
    fi

    local agent_runtime_dir="/tmp/xdg-runtime-agent-$DISPLAY_NUM"
    mkdir -p "$agent_runtime_dir"
    chmod 700 "$agent_runtime_dir"

    write_agent_xdg_user_dirs "$agent_config_home"
    seed_xfconf_from_template "$agent_config_home"
    ensure_xfdesktop_single_click "$agent_config_home"
    ensure_xfwm4_no_compositing "$agent_config_home"
    ensure_xfwm4_no_wheel_shortcuts "$agent_config_home"

    # env -i wipes the inherited environment; we re-inject only what XFCE
    # legitimately needs. Notably absent: DBUS_SESSION_BUS_ADDRESS,
    # XDG_SESSION_*, GNOME_*, WAYLAND_DISPLAY, DESKTOP_SESSION.
    # MOZ_REMOTE_SETTINGS_DEVTOOLS reaches a Firefox opened from the menu, so the
    # profile's services.settings.server is honoured there too.
    # XDG_DESKTOP_DIR pins xfdesktop to the agent's dir directly (some
    # versions of glib's g_get_user_special_dir read the env var before
    # falling back to user-dirs.dirs; we set both for belt-and-suspenders).
    # XDG_DATA_HOME points at an agent-private data dir so the dbus service
    # override (seed_agent_dbus_service_overrides) actually wins over
    # /usr/share/dbus-1/services on the agent's session bus.
    # GIO_USE_VOLUME_MONITOR=unix tells GIO to use only its built-in unix
    # monitor — gvfs-{udisks2,afc,goa,gphoto2,mtp}-volume-monitor are never
    # queried, never D-Bus-activated, never leak.
    # Brace-wrapped + fully redirected so the backgrounded pipeline doesn't
    # inherit the caller's stdin/stdout/stderr. Without this, awk in
    # log_filter_xfce keeps the parent's stderr fd open, and start.sh's
    # `bash $AGENT_DISPLAY_SCRIPT start | while read line` blocks forever
    # waiting for that fd to close. `disown` removes the job from the
    # shell's job table so SIGHUP isn't sent on script exit.
    {
        env -i \
            HOME="$HOME" \
            USER="$USER" \
            LOGNAME="${LOGNAME:-$USER}" \
            SHELL="${SHELL:-/bin/bash}" \
            PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
            LANG="${LANG:-en_US.UTF-8}" \
            LC_ALL="${LC_ALL:-en_US.UTF-8}" \
            DISPLAY=":$DISPLAY_NUM" \
            XDG_RUNTIME_DIR="$agent_runtime_dir" \
            XDG_CONFIG_HOME="$agent_config_home" \
            XDG_DATA_HOME="$agent_data_home" \
            XDG_DESKTOP_DIR="$AGENT_DESKTOP_DIR" \
            XDG_CURRENT_DESKTOP="XFCE" \
            XDG_SESSION_DESKTOP="xfce" \
            GIO_USE_VOLUME_MONITOR=unix \
            MOZ_REMOTE_SETTINGS_DEVTOOLS=1 \
            dbus-run-session -- startxfce4 2>&1 \
            | log_filter_xfce >> "$LOG_DIR/xfce_agent.log"
    } </dev/null >/dev/null 2>&1 &
    # $! is the brace-group subshell PID; stop() finds the real session by
    # DISPLAY-scoped pkill, so this is purely informational.
    echo $! > "$PID_DIR/xfce.pid"
    disown 2>/dev/null || true
    # Give the session a moment to bring up xfwm4, xfdesktop, xfce4-panel.
    sleep 3
    # On a true fresh install the panel files don't exist until xfce4-panel
    # writes them above; re-run the patch now that they should be on disk.
    seed_agent_panel_firefox "$agent_config_home"
    mark_launcher_trusted_in_session
    echo "  XFCE session started (PID $(cat $PID_DIR/xfce.pid), log: $LOG_DIR/xfce_agent.log)"
    echo "  Agent desktop:    $AGENT_DESKTOP_DIR"
    echo "  Agent XFCE config: $agent_config_home"
}

# ---------------------------------------------------------------------------
# Browser detection & configuration
# ---------------------------------------------------------------------------

detect_browser() {
    # If user set GUAARDVARK_AGENT_BROWSER, respect it
    if [ -n "$GUAARDVARK_AGENT_BROWSER" ]; then
        echo "$GUAARDVARK_AGENT_BROWSER"
        return
    fi
    # Auto-detect: prefer firefox, fall back to chromium/chrome
    if command -v firefox &>/dev/null; then
        echo "firefox"
    elif command -v chromium-browser &>/dev/null; then
        echo "chromium-browser"
    elif command -v chromium &>/dev/null; then
        echo "chromium"
    elif command -v google-chrome &>/dev/null; then
        echo "google-chrome"
    elif command -v google-chrome-stable &>/dev/null; then
        echo "google-chrome-stable"
    else
        echo ""
    fi
}

browser_profile_dir() {
    local browser="$1"
    case "$browser" in
        firefox|firefox-esr)
            echo "$DATA_DIR/firefox_profile"
            ;;
        chromium*|google-chrome*)
            echo "$DATA_DIR/chromium_profile"
            ;;
        *)
            echo "$DATA_DIR/browser_profile"
            ;;
    esac
}

browser_display_name() {
    local browser="$1"
    case "$browser" in
        firefox|firefox-esr) echo "Firefox" ;;
        chromium*) echo "Chromium" ;;
        google-chrome*) echo "Chrome" ;;
        *) echo "$browser" ;;
    esac
}

# Build the env prefix to force X11 (not Wayland) on the virtual display.
# Docker/headless systems don't have Wayland, so this is a no-op there.
browser_env_prefix() {
    local env_prefix="DISPLAY=:$DISPLAY_NUM MOZ_REMOTE_SETTINGS_DEVTOOLS=1"
    # If the host session is Wayland, override to force X11 for the virtual display
    if [ -n "$WAYLAND_DISPLAY" ] || [ "$XDG_SESSION_TYPE" = "wayland" ]; then
        env_prefix="$env_prefix MOZ_ENABLE_WAYLAND=0 GDK_BACKEND=x11 WAYLAND_DISPLAY= XDG_SESSION_TYPE=x11"
    fi
    echo "$env_prefix"
}

# Build the browser launch command with profile flags
browser_launch_cmd() {
    local browser="$1"
    local profile_dir="$2"
    local url="${3:-}"  # optional URL to open

    case "$browser" in
        firefox|firefox-esr)
            echo "$browser --no-remote --remote-debugging-port 9222 --profile $profile_dir $url"
            ;;
        chromium*|google-chrome*)
            echo "$browser --no-first-run --no-default-browser-check --user-data-dir=$profile_dir $url"
            ;;
        *)
            echo "$browser $url"
            ;;
    esac
}

# Copying the user's browser sign-ins into the agent's browser is opt-in:
# Settings -> Agent Display writes this file, and nothing is copied without it.
BROWSER_SIGNIN_COPY_FLAG="$DATA_DIR/copy_browser_signins.on"

browser_signin_copy_enabled() {
    [ -f "$BROWSER_SIGNIN_COPY_FLAG" ]
}

# Earlier versions copied the user's whole Firefox profile on every start:
# history, bookmarks, open tabs, form entries, preferences and the add-on list
# as well as sign-ins. Remove those copies once, so they stop showing up in the
# agent's address bar. Cookies and saved logins already in the agent profile
# are left alone: the agent may be signed in to sites with them.
remove_copied_browsing_data() {
    local profile_dir="$1"
    [ -d "$profile_dir" ] || return 0
    [ -f "$profile_dir/.signins_only" ] && return 0
    local pid
    for pid in $(pgrep firefox 2>/dev/null); do
        grep -qaz "DISPLAY=:$DISPLAY_NUM" /proc/$pid/environ 2>/dev/null && return 0
    done
    rm -f "$profile_dir"/places.sqlite* "$profile_dir"/favicons.sqlite* \
          "$profile_dir"/formhistory.sqlite* "$profile_dir"/content-prefs.sqlite* \
          "$profile_dir"/permissions.sqlite* "$profile_dir"/storage-sync-v2.sqlite* \
          "$profile_dir"/prefs.js "$profile_dir"/compatibility.ini "$profile_dir"/times.json \
          "$profile_dir"/addonStartup.json.lz4 "$profile_dir"/extensions.json \
          "$profile_dir"/extension-preferences.json "$profile_dir"/handlers.json \
          "$profile_dir"/signedInUser.json "$profile_dir"/sessionstore.jsonlz4 \
          "$profile_dir"/cert_override.txt 2>/dev/null
    rm -rf "$profile_dir/sessionstore-backups" "$profile_dir/bookmarkbackups" 2>/dev/null
    : > "$profile_dir/.signins_only"
    echo "  Removed browsing history and preferences copied by an earlier version"
}

# Copy the user's browser sign-ins (cookies, saved logins, site sign-in storage)
# into the agent's profile, when the user has switched that on.
sync_browser_session() {
    local browser="$1"
    local profile_dir="$2"

    case "$browser" in
        firefox|firefox-esr) remove_copied_browsing_data "$profile_dir" ;;
    esac
    if ! browser_signin_copy_enabled; then
        echo "  Browser sign-ins not copied (switch on in Settings > Agent Display)"
        return 0
    fi

    case "$browser" in
        firefox|firefox-esr)
            sync_firefox_session "$profile_dir"
            ;;
        chromium*|google-chrome*)
            sync_chromium_session "$profile_dir"
            ;;
    esac
}

sync_firefox_session() {
    local profile_dir="$1"
    local user_profile
    user_profile=$(find "$HOME/snap/firefox/common/.mozilla/firefox" "$HOME/.mozilla/firefox" "$HOME/.config/mozilla/firefox" \
        -maxdepth 1 -name "*.default-release" -type d 2>/dev/null | head -1)
    if [ -z "$user_profile" ]; then
        user_profile=$(find "$HOME/snap/firefox/common/.mozilla/firefox" "$HOME/.mozilla/firefox" "$HOME/.config/mozilla/firefox" \
            -maxdepth 1 -name "*.default" -type d 2>/dev/null | head -1)
    fi
    if [ -z "$user_profile" ] || [ ! -d "$user_profile" ]; then
        echo "  No Firefox profile found to sync cookies from (fresh profile)"
        return 0
    fi

    # Refuse to clobber a live agent Firefox — its locks would corrupt the
    # SQLite copy and our cp would race its writes. If the agent has Firefox
    # open on :99, leave the profile alone.
    for pid in $(pgrep firefox 2>/dev/null); do
        if grep -qaz "DISPLAY=:$DISPLAY_NUM" /proc/$pid/environ 2>/dev/null; then
            echo "  Agent Firefox is running on :$DISPLAY_NUM (PID $pid) — skipping sync to avoid corruption"
            return 0
        fi
    done

    echo "  Syncing session from: $user_profile"
    mkdir -p "$profile_dir"

    # Stale lock files from a previous run would make Firefox refuse to open
    # the profile we just rewrote. Safe to remove because we verified above
    # that no agent Firefox is running.
    rm -f "$profile_dir"/lock "$profile_dir"/.parentlock
    # Stale sidecars from a previous (different-shape) sync would confuse
    # SQLite — wipe them so each DB gets a clean pair from the user profile.
    rm -f "$profile_dir"/*.sqlite-wal "$profile_dir"/*.sqlite-shm "$profile_dir"/*.sqlite-journal

    # SQLite databases — user's Firefox holds an exclusive lock, so
    # `sqlite3 .backup` fails. Copying `.sqlite` alone loses everything still
    # sitting in the `-wal` (recent logins, cookies). Copy main + wal + shm
    # together so the agent's Firefox replays the WAL on first open. Worst
    # case the WAL tail is mid-write and SQLite drops the corrupt frame —
    # acceptable, far better than a stale main file.
    # Sign-in data only. History, bookmarks, form entries, open tabs,
    # preferences and the add-on list stay in the user's own profile: they are
    # not needed to be signed in, and Firefox's own state files copied from a
    # running browser do not belong in another profile.
    local sqlite_dbs="cookies.sqlite key4.db webappsstore.sqlite storage.sqlite signons.sqlite"
    for db in $sqlite_dbs; do
        [ -f "$user_profile/$db" ] || continue
        cp "$user_profile/$db" "$profile_dir/$db" 2>/dev/null
        [ -f "$user_profile/$db-wal" ] && cp "$user_profile/$db-wal" "$profile_dir/$db-wal" 2>/dev/null
        [ -f "$user_profile/$db-shm" ] && cp "$user_profile/$db-shm" "$profile_dir/$db-shm" 2>/dev/null
    done

    # logins.json holds saved passwords (encrypted with key4.db); containers.json
    # names the containers some cookies belong to.
    for f in logins.json logins-backup.json containers.json; do
        [ -f "$user_profile/$f" ] && cp "$user_profile/$f" "$profile_dir/$f" 2>/dev/null
    done

    # IndexedDB + localStorage + OPFS — modern SPAs (Claude, Gemini,
    # YouTube Studio, Reddit's new UI) keep auth tokens HERE, not in cookies.
    # --delete drops any agent-side cruft so the agent matches user state.
    if [ -d "$user_profile/storage" ]; then
        rsync -a --delete --quiet "$user_profile/storage/" "$profile_dir/storage/" 2>/dev/null
        echo "  Synced storage/ ($(du -sh "$profile_dir/storage" 2>/dev/null | cut -f1) — IndexedDB/localStorage/OPFS)"
    fi

    echo "  Sign-ins copied (cookies, saved logins, site sign-in storage)"
    # Harden permissions on synced credential files
    chmod 700 "$profile_dir"
    chmod 600 "$profile_dir"/{key4.db,logins.json,cookies.sqlite} 2>/dev/null
    [ -d "$profile_dir/storage" ] && chmod -R go-rwx "$profile_dir/storage"
}

sync_chromium_session() {
    local profile_dir="$1"
    # Chromium/Chrome stores profiles differently
    local user_profile=""
    for candidate in "$HOME/.config/chromium/Default" "$HOME/.config/google-chrome/Default" \
                     "$HOME/.config/chromium/Profile 1" "$HOME/.config/google-chrome/Profile 1"; do
        if [ -d "$candidate" ]; then
            user_profile="$candidate"
            break
        fi
    done
    if [ -n "$user_profile" ]; then
        echo "  Syncing session from: $user_profile"
        mkdir -p "$profile_dir/Default"
        for f in Cookies "Login Data"; do
            [ -f "$user_profile/$f" ] && cp "$user_profile/$f" "$profile_dir/Default/$f" 2>/dev/null
        done
        if [ -d "$user_profile/Local Storage" ]; then
            rsync -a --quiet "$user_profile/Local Storage/" "$profile_dir/Default/Local Storage/" 2>/dev/null
        fi
        echo "  Sign-ins copied (cookies, saved logins, site storage)"
        # Harden permissions on synced credential files
        chmod 700 "$profile_dir" "$profile_dir/Default" 2>/dev/null
        chmod 600 "$profile_dir/Default/Cookies" "$profile_dir/Default/Login Data" 2>/dev/null
        [ -d "$profile_dir/Default/Local Storage" ] && chmod -R go-rwx "$profile_dir/Default/Local Storage"
    else
        echo "  No Chromium/Chrome profile found to sync cookies from (fresh profile)"
    fi
}

# Ensure browser profile has required settings on first run
init_browser_profile() {
    local browser="$1"
    local profile_dir="$2"

    mkdir -p "$profile_dir"

    case "$browser" in
        firefox|firefox-esr)
            # user.js: HARDWIRED on every start. The template at
            # scripts/firefox_user.js.template is the source of truth for the
            # agent's prefs (theme, homepage, AI disable, etc.). We
            # unconditionally copy it into the profile so any UI changes the
            # user (or Firefox auto-config) made to prefs.js since the last
            # restart get reverted. user.js takes precedence over prefs.js on
            # Firefox startup, so the next launch reads the canonical values.
            local template="$GUAARDVARK_ROOT/scripts/firefox_user.js.template"
            if [ -f "$template" ]; then
                echo "  Hardwiring user.js from $template"
                cp "$template" "$profile_dir/user.js"
            else
                # Template missing — fall back to a minimal inline copy so the
                # agent display still comes up. The repo should always have
                # the template; this branch is defense in depth.
                echo "  WARN: $template missing; writing minimal default user.js"
                cat > "$profile_dir/user.js" << 'FIREFOXJS'
// Guaardvark Agent — minimal fallback (template was missing at start time)
user_pref("extensions.activeThemeID", "firefox-compact-light@mozilla.org");
user_pref("browser.theme.content-theme", 1);
user_pref("ui.systemUsesDarkTheme", 0);
user_pref("layout.css.prefers-color-scheme.content-override", 1);
user_pref("browser.ml.chat.enabled", false);
user_pref("browser.ml.enable", false);
user_pref("permissions.default.desktop-notification", 2);
user_pref("browser.startup.page", 1);
user_pref("browser.startup.homepage", "about:blank");
user_pref("media.autoplay.default", 5);
FIREFOXJS
            fi
            # The template has no web access block; put the current one back.
            local py="$GUAARDVARK_ROOT/backend/venv/bin/python"
            [ -x "$py" ] || py="$(command -v python3)"
            (cd "$GUAARDVARK_ROOT" && "$py" -m backend.utils.agent_web_gate apply --profile "$profile_dir") \
                || echo "  WARN: could not apply the web access block"
            # Clean stale lock files
            rm -f "$profile_dir/lock" "$profile_dir/.parentlock" 2>/dev/null
            ;;

        chromium*|google-chrome*)
            # Chromium preferences
            mkdir -p "$profile_dir/Default"
            if [ ! -f "$profile_dir/Default/Preferences" ]; then
                echo "  Creating default Chromium preferences for agent"
                cat > "$profile_dir/Default/Preferences" << 'CHROMEJSON'
{
  "browser": {
    "check_default_browser": false,
    "show_home_button": false
  },
  "homepage": "about:blank",
  "session": {
    "restore_on_startup": 5
  },
  "profile": {
    "default_content_setting_values": {
      "notifications": 2
    }
  },
  "autofill": {
    "enabled": false
  }
}
CHROMEJSON
            fi
            # Clean Chromium lock files
            rm -f "$profile_dir/SingletonLock" "$profile_dir/SingletonSocket" \
                  "$profile_dir/SingletonCookie" 2>/dev/null
            ;;
    esac
}

# ---------------------------------------------------------------------------
# Main actions
# ---------------------------------------------------------------------------

BROWSER=$(detect_browser)
BROWSER_NAME=$(browser_display_name "$BROWSER")
PROFILE_DIR=$(browser_profile_dir "$BROWSER")
ENV_PREFIX=$(browser_env_prefix)

start() {
    # Restrict default permissions — credential files should not be world/group-readable
    umask 077

    echo "Starting Agent Virtual Display (:$DISPLAY_NUM @ ${RESOLUTION%x*})..."

    if [ -z "$BROWSER" ]; then
        echo "  WARNING: No supported browser found (firefox, chromium, or chrome)."
        echo "  Install one with: sudo apt install firefox  OR  sudo apt install chromium-browser"
        echo "  Continuing without browser support..."
    else
        echo "  Browser: $BROWSER_NAME ($BROWSER)"
    fi

    # Xvfb
    if pgrep -f "Xvfb :$DISPLAY_NUM" > /dev/null 2>&1; then
        echo "  Xvfb already running"
    else
        Xvfb :$DISPLAY_NUM -screen 0 $RESOLUTION -ac -s 0 -dpms >/dev/null 2>&1 &
        echo $! > "$PID_DIR/xvfb.pid"
        sleep 1
        echo "  Xvfb started (PID $(cat $PID_DIR/xvfb.pid))"
    fi

    # Desktop environment — single XFCE session brings up wallpaper, panel,
    # desktop icons, app menu, and Thunar file manager. Replaces the previous
    # openbox + tint2 + wallpaper + pcmanfm + custom tkinter launcher stack.
    start_xfce_session

    # Browser profile prep ONLY. We sync cookies/session into the agent's
    # profile dir so when the agent decides to launch Firefox itself (via
    # the XFCE app menu, a .desktop shortcut, or its own click logic), it
    # gets the user's logged-in profile. We do NOT auto-launch the browser
    # — the agent boots to a clean desktop and opens what it needs.
    if [ -n "$BROWSER" ]; then
        sync_browser_session "$BROWSER" "$PROFILE_DIR"
        init_browser_profile "$BROWSER" "$PROFILE_DIR"
    fi

    # VNC server (for watching the agent) — passwordless, localhost-only.
    # Local single-user machine; -localhost binds 127.0.0.1 only, so the
    # network boundary is the security boundary. No password to type.
    if pgrep -f "x11vnc.*-rfbport $VNC_PORT" > /dev/null 2>&1; then
        echo "  x11vnc already running"
    else
        # -bg dropped so we can pipe through log_filter_x11vnc.
        # -noxdamage suppresses the XDAMAGE-not-working warning quartet at the
        # source (cheaper than filtering it). The filter still strips x11vnc's
        # own DD/MM/YYYY stamp and replaces it with ISO.
        #
        # Brace-wrapped + fully redirected for the same reason as the XFCE
        # pipeline above: keep the long-lived awk filter from holding the
        # parent shell's pipe open, which would block start.sh's read loop.
        {
            env -u WAYLAND_DISPLAY -u XDG_SESSION_TYPE \
                DISPLAY=:$DISPLAY_NUM \
                x11vnc -nopw -localhost -forever -shared -rfbport $VNC_PORT \
                -noxdamage -o /dev/stdout 2>&1 \
                | log_filter_x11vnc >> "$LOG_DIR/x11vnc_agent.log"
        } </dev/null >/dev/null 2>&1 &
        disown 2>/dev/null || true
        sleep 1
        echo "  x11vnc started on port $VNC_PORT (passwordless, localhost-only)"
    fi

    echo ""
    echo "Agent Virtual Display ready!"
    echo "  Display:   :$DISPLAY_NUM"
    echo "  VNC:       localhost:$VNC_PORT"
    if browser_signin_copy_enabled; then
        echo "  Browser:   $BROWSER_NAME (with your sign-ins)"
    else
        echo "  Browser:   $BROWSER_NAME"
    fi
    echo ""
    echo "Connect TigerVNC to localhost:$VNC_PORT to watch the agent."
}

# True when PID's environment has exactly VAR=VALUE.
_env_is() {
    tr '\0' '\n' < "/proc/$1/environ" 2>/dev/null | grep -qxF -- "$2"
}

# The install PID belongs to, when that is an install other than this one.
_other_install() {
    local root
    root=$(proc_install_root "$1")
    [ -n "$root" ] && [ "$root" != "$(cd "$GUAARDVARK_ROOT" 2>/dev/null && pwd -P)" ] && printf '%s' "$root"
    return 0
}

# Who runs the X server for :$DISPLAY_NUM. Sets DISPLAY_OWNER to "ours", "none", the
# path of another install, or "unknown" (an Xvfb no install claims), and OUR_XVFB
# to this install's Xvfb PIDs. The display number is one per machine, so every
# program on it belongs to whoever runs its X server.
find_display_owner() {
    local pid root pidfile_pid=""
    DISPLAY_OWNER=none; DISPLAY_OWNER_PID=""; OUR_XVFB=""
    [ -f "$PID_DIR/xvfb.pid" ] && pidfile_pid=$(tr -dc '0-9' < "$PID_DIR/xvfb.pid" 2>/dev/null)
    for pid in $(pgrep -f "Xvfb :$DISPLAY_NUM( |$)" 2>/dev/null); do
        root=$(proc_install_root "$pid")
        if proc_in_install "$pid" "$GUAARDVARK_ROOT" || { [ -z "$root" ] && [ "$pid" = "$pidfile_pid" ]; }; then
            DISPLAY_OWNER=ours; OUR_XVFB="$OUR_XVFB $pid"
        elif [ "$DISPLAY_OWNER" != ours ]; then
            DISPLAY_OWNER=${root:-unknown}; DISPLAY_OWNER_PID=$pid
        fi
    done
}

# True when PID is a program on this install's agent display. With no X server
# left, a leftover counts only when it carries this install's agent XFCE config.
on_our_display() {
    _env_is "$1" "DISPLAY=:$DISPLAY_NUM" || return 1
    [ -z "$(_other_install "$1")" ] || return 1
    case "$DISPLAY_OWNER" in
        ours) return 0 ;;
        none) proc_in_install "$1" "$GUAARDVARK_ROOT" \
                  || _env_is "$1" "XDG_CONFIG_HOME=$DATA_DIR/xfce_config" ;;
        *) return 1 ;;
    esac
}

# True when PID is the agent browser running this install's profile, named by
# the path as given or with symlinks resolved.
runs_our_profile() {
    local args dir
    args=$(tr '\0' ' ' < "/proc/$1/cmdline" 2>/dev/null) || args=""
    [ -n "$args" ] || args=$(ps -o args= -p "$1" 2>/dev/null)
    for dir in "$DATA_DIR" "$(cd "$DATA_DIR" 2>/dev/null && pwd -P)"; do
        [ -n "$dir" ] || continue
        case "$args " in
            *" $dir/firefox_profile "*|*" $dir/firefox_profile/"*) return 0 ;;
            *"=$dir/chromium_profile "*|*"=$dir/chromium_profile/"*) return 0 ;;
        esac
    done
    return 1
}

stop() {
    echo "Stopping Agent Virtual Display..."
    find_display_owner
    case "$DISPLAY_OWNER" in
        ours|none) ;;
        unknown) echo "  Xvfb :$DISPLAY_NUM (PID $DISPLAY_OWNER_PID) was not started by this install; leaving it and the programs on it running." ;;
        *) echo "  Display :$DISPLAY_NUM belongs to the Guaardvark install at $DISPLAY_OWNER (Xvfb PID $DISPLAY_OWNER_PID); leaving it running." ;;
    esac

    # Helper: kill processes by pattern only when they're on OUR display.
    # Each process gets its own /proc/$pid/environ scan so we don't touch
    # the user's host-session XFCE (which is also xfce4-session, just on a
    # different DISPLAY).
    kill_on_agent_display() {
        local pattern="$1" label="$2"
        for pid in $(pgrep -f "$pattern" 2>/dev/null); do
            if on_our_display "$pid"; then
                kill "$pid" 2>/dev/null && echo "  Killed $label (PID $pid)"
            fi
        done
    }

    # 1. PID files first (clean shutdown path). A number in them may since have been
    # reused by another process, so it is signalled only while it is still ours.
    for proc in xfce agent_browser agent_firefox \
                pcmanfm nautilus tint2 openbox matchbox xvfb; do
        pid_file="$PID_DIR/${proc}.pid"
        if [ -f "$pid_file" ]; then
            pid=$(tr -dc '0-9' < "$pid_file" 2>/dev/null)
            if [ -n "$pid" ] && proc_alive "$pid"; then
                if proc_in_install "$pid" "$GUAARDVARK_ROOT" || on_our_display "$pid" \
                        || runs_our_profile "$pid" || [[ " $OUR_XVFB " == *" $pid "* ]]; then
                    kill "$pid" 2>/dev/null && echo "  Stopped $proc (PID $pid)" || true
                else
                    echo "  $proc: PID $pid is not this install's; leaving it running."
                fi
            fi
            rm -f "$pid_file"
        fi
    done

    # 2. XFCE session — scoped strictly to our DISPLAY so the host session survives.
    for pat in xfce4-session xfdesktop xfce4-panel xfwm4 xfsettingsd xfce4-power-manager \
               xfconfd Thunar xfce4-notifyd light-locker; do
        kill_on_agent_display "$pat" "$pat"
    done

    # 2b. Systemd-spawned helpers that XFCE pulls in via xdg-autostart / portal /
    # gvfs activation. They run under user@1000.service, not the XFCE session,
    # so they survive xfce4-session teardown — that's the source of the dbus
    # connection leak ("LimitsExceeded for UID 1000") after many restarts.
    # The kill_on_agent_display helper checks /proc/$pid/environ for DISPLAY=:99
    # so the user's real GNOME session is never touched.
    for pat in evolution-source-registry evolution-calendar-factory \
               evolution-addressbook-factory gvfs-udisks2-volume-monitor \
               gvfs-afc-volume-monitor gvfs-goa-volume-monitor gvfs-gphoto2-volume-monitor \
               gvfs-mtp-volume-monitor goa-daemon "geoclue-2.0/demos/agent" \
               xdg-desktop-portal tracker-miner-fs xfce-polkit; do
        kill_on_agent_display "$pat" "$pat"
    done

    # 3. Window-manager / panel orphans from older runs (no PID files).
    kill_on_agent_display "openbox" "orphan openbox"
    kill_on_agent_display "tint2" "orphan tint2"
    kill_on_agent_display "pcmanfm.*--desktop" "orphan pcmanfm"

    # 4. Browser + display server + VNC.
    local pid stopped_browser=0
    for pid in $(pgrep -f "firefox.*firefox_profile|chrom.*chromium_profile" 2>/dev/null); do
        runs_our_profile "$pid" && kill "$pid" 2>/dev/null && stopped_browser=1
    done
    [ "$stopped_browser" = 1 ] && echo "  Stopped agent browser"
    for pid in $OUR_XVFB; do
        kill "$pid" 2>/dev/null && echo "  Killed Xvfb :$DISPLAY_NUM (PID $pid)"
    done
    local vnc_found=0
    for pid in $(pgrep -f "x11vnc.*-rfbport $VNC_PORT( |$)" 2>/dev/null); do
        vnc_found=1
        if proc_in_install "$pid" "$GUAARDVARK_ROOT" || on_our_display "$pid"; then
            kill "$pid" 2>/dev/null && echo "  Stopped x11vnc (PID $pid)"
        else
            echo "  x11vnc on port $VNC_PORT (PID $pid) is not this install's; leaving it running."
        fi
    done
    [ "$vnc_found" = 1 ] || echo "  x11vnc not running"

    # 5. Last resort: free the VNC port if this install's process still holds it.
    for pid in $(port_listener_pids "$VNC_PORT"); do
        if proc_in_install "$pid" "$GUAARDVARK_ROOT" || on_our_display "$pid"; then
            kill "$pid" 2>/dev/null && echo "  Killed process holding port $VNC_PORT (PID $pid)"
        else
            echo "  Port $VNC_PORT is held by PID $pid outside this install; leaving it running."
        fi
    done

    echo "Agent Virtual Display stopped."
}

status() {
    echo "Agent Virtual Display Status:"
    echo "  Browser:  $BROWSER_NAME ($BROWSER)"
    pgrep -f "Xvfb :$DISPLAY_NUM" > /dev/null 2>&1 && echo "  Xvfb:     RUNNING" || echo "  Xvfb:     STOPPED"

    # XFCE on OUR display only — pgrep would otherwise hit the user's
    # host session too.
    local xfce_pid=""
    for pid in $(pgrep -f "xfce4-session" 2>/dev/null); do
        if grep -qaz "DISPLAY=:$DISPLAY_NUM" /proc/$pid/environ 2>/dev/null; then
            xfce_pid=$pid
            break
        fi
    done
    [ -n "$xfce_pid" ] && echo "  XFCE:     RUNNING (PID $xfce_pid)" || echo "  XFCE:     STOPPED"

    local browser_running=false
    case "$BROWSER" in
        firefox|firefox-esr) pgrep -f "firefox.*firefox_profile" > /dev/null 2>&1 && browser_running=true ;;
        *) pgrep -f "$BROWSER.*$(basename $PROFILE_DIR)" > /dev/null 2>&1 && browser_running=true ;;
    esac
    $browser_running && echo "  Browser:  RUNNING" || echo "  Browser:  STOPPED (agent will launch on demand)"

    pgrep -f "x11vnc.*-rfbport $VNC_PORT" > /dev/null 2>&1 && echo "  x11vnc:   RUNNING (port $VNC_PORT)" || echo "  x11vnc:   STOPPED"
}

sync_only() {
    # Re-sync the user's browser profile into the agent profile WITHOUT
    # touching Xvfb, XFCE, x11vnc, etc. Called by start.sh on every boot so
    # cookies/logins added since the last sync propagate even when the agent
    # display has been up the whole time.
    if [ -z "$BROWSER" ]; then
        echo "No browser configured — skipping sync"
        return 0
    fi
    echo "Refreshing $BROWSER_NAME sign-ins..."
    sync_browser_session "$BROWSER" "$PROFILE_DIR"
    init_browser_profile "$BROWSER" "$PROFILE_DIR"
}

# Hard guard: this whole subsystem is X11 (Xvfb + x11vnc + XFCE) and cannot run
# on macOS without XQuartz. Bail before start/restart/sync so we don't emit
# BSD-sed errors or half-start a broken display. start.sh already skips us on
# macOS; this protects direct/plugin invocation too (#41). stop/status stay safe.
if [ "$(uname -s 2>/dev/null)" = Darwin ]; then
    case "${1:-start}" in
        start|restart|sync)
            echo "Agent virtual display is Linux/X11-only — skipped on macOS (no Xvfb/X11)."
            exit 0
            ;;
    esac
fi

# The desktop is built from system packages a lean install may not carry (the
# Windows app's Linux image and the default container image leave them out).
# Without this check Xvfb or the session failed in the background and the
# caller saw exit 0 with nothing on the display.
missing_display_tools() {
    local tool missing=""
    # The session only logs a warning when its panel, window manager, desktop or
    # file manager is absent, and comes up bare: nothing for the agent to click.
    for tool in Xvfb x11vnc startxfce4 dbus-run-session xfwm4 xfce4-panel xfdesktop xfsettingsd thunar; do
        command -v "$tool" > /dev/null 2>&1 || missing="$missing $tool"
    done
    # Thunar will not run a desktop launcher without gvfs to hold its trust mark:
    # the Firefox icon then does nothing when clicked.
    [ -x /usr/libexec/gvfsd-metadata ] || [ -x /usr/lib/gvfs/gvfsd-metadata ] || missing="$missing gvfs"
    echo "${missing# }"
}
case "${1:-start}" in
    start|restart)
        MISSING_TOOLS="$(missing_display_tools)"
        if [ -n "$MISSING_TOOLS" ]; then
            echo "The agent desktop is not installed on this system (missing: $MISSING_TOOLS)." >&2
            echo "Install it with: sudo apt install xvfb x11vnc xfce4-session xfwm4 xfce4-panel xfdesktop4 xfce4-settings thunar gvfs dbus-x11 xdotool scrot" >&2
            exit 3
        fi
        ;;
esac

# Two starters can ask at the same moment: start.sh when a plugin needs the
# display, and the backend when the Agent Screen or an agent tool does. Each
# found no session on the display and launched one, and the second session's
# xfdesktop and at-spi-bus-launcher aborted ("another desktop manager is
# already running"), which the host showed as crash reports. Starts take
# turns; the second finds the session running. -o keeps the session's
# long-lived children from holding the lock.
locked_start() {
    if [ -n "$AGENT_DISPLAY_START_LOCKED" ] || ! command -v flock > /dev/null 2>&1; then
        start
        return
    fi
    mkdir -p "$PID_DIR"
    AGENT_DISPLAY_START_LOCKED=1 flock -o -w 180 "$PID_DIR/agent_display.start.lock" bash "$0" start
}

case "${1:-start}" in
    start)  locked_start ;;
    stop)   stop ;;
    status) status ;;
    sync)   sync_only ;;
    restart) stop; sleep 2; locked_start ;;
    *) echo "Usage: $0 {start|stop|status|sync|restart}" ;;
esac

# ---------------------------------------------------------------------------
# Manual verification after running start.sh:
# ---------------------------------------------------------------------------
#   1. Connect noVNC at localhost:5999 (passwordless, localhost-only — x11vnc -nopw)
#   2. Should see: blue/blue-gradient wallpaper, Documents/Downloads/Outreach Drafts
#      folder icons on desktop, clickable Firefox icon, bottom taskbar
#   3. Take a screenshot for documentation: scrot data/training/desktop_baseline.png
#      (or use the agent_screen_capture tool via the API)
# ---------------------------------------------------------------------------
