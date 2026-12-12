# Remote Access

Lets the Guaardvark phone app use this machine at home and away. It is off in a fresh install: nothing here runs, listens, downloads or connects until Remote access is turned on in Settings.

A phone is paired at the machine by scanning a QR code. It receives its own token, which the machine can revoke. Away from home the phone connects through Tailscale; nothing is opened to the internet and the phone never holds the machine's API key.

## Layout

```
plugins/remote_access/
  plugin.json             the plugin manifest: the service, its port and its Install step
  scripts/                start, stop and install
  gvremote/               the service (python -m gvremote.server), nothing imported from the backend
    proxy.py              checks the phone's token, forwards to the backend with the machine key.
                          Port 8211, HTTPS, for phones on the home network; port 8213, plain HTTP on
                          127.0.0.1 only, where `tailscale serve` hands requests over
    tls.py                the home network's certificate (data/tls, key 0600); its fingerprint goes in the QR
    code_routes.py        what a phone may not do until "Allow running code" is on for it: routes, chat
                          bodies, tool cards and live messages, each with its reason
    socketio.py           reads the phone's live messages to hold back the ones code_routes names
    phone_safe_writes.txt every other write route of the backend, reviewed as safe for a phone
    phone_safe_reads.txt  the read routes that were looked at; the audit names one that is not listed
    route_audit.py        compares the lists with the routes and live events a running Guaardvark has
    admin.py, page.html   port 8212 on loopback only: the page with the QR code, phones and Tailscale steps
    store.py              pairing codes (memory) and phones: token digests and the code switch (data/state.json)
    tailscale.py          tailscaled in userspace with its own state and socket; sign-in link; serve
    install.py            downloads and verifies Tailscale's static programs from pkgs.tailscale.com
                          (Install, and Update on the page: nothing looks for new versions by itself)
    network_access.py     follows Guaardvark's Network Access setting (read from the backend every 3 s)
    qr.py, pairing.py     the QR encoder and what the code says
backend/api/remote_access_api.py                    /api/remote-access/status: is this browser on the machine itself
frontend/src/pages/RemoteAccessPage.jsx             the Remote Access page (embeds the service's own page)
frontend/src/components/settings/RemoteAccessSection.jsx   the switch in Settings
backend/tests/remote_access/                        pytest, for the service and the route
```

Everything the service writes is under `plugins/remote_access/data/` (ignored by git, and left out of Interconnector sync): paired phones, the certificate and its key, the Tailscale programs and this machine's Tailscale identity. Back that folder up with the install; deleting it unpairs every phone.

## Turning it on

In a browser on the machine itself, open Settings, find Remote Access and turn the switch on, then press Pair a phone. On that page press Show QR code and scan it with the phone app (Add machine, then Scan the QR code on your machine). The switch is the plugin's enable and start, so the service is also listed on the Plugins page, and it comes back with Guaardvark after a restart until it is turned off.

Phones connect only where Network Access allows (see below); a fresh install starts at "This machine only", where the page works and phones are refused until that setting is changed.

The page's Install step downloads Tailscale; pairing on the home network works without it. Away from home needs a Tailscale account, signed in on the machine from the page's "Away from home" steps and on the phone in the Tailscale app.

## What it opens

- Port 8211, HTTPS, on the home network: the phones' door. A phone must present the token it got at pairing; the certificate is made on this machine and pinned by the phone from the QR code.
- Port 8212 on loopback only: the page with the QR code, at http://127.0.0.2:8212/ (http://[::1]:8212/ where 127.0.0.2 cannot be bound). On 127.0.0.1:8212 the service answers only `/health` and sends a browser on to the page. Other devices cannot open it.
- Port 8213, 127.0.0.1 only: where Tailscale hands over requests that arrive on the machine's tailnet name.
- Nothing is opened to the internet, and the phone never holds the machine's API key.

### Tailscale reaches every port on 127.0.0.1

tailscaled runs in userspace networking (no root, no network interface), and in that mode it hands any tailnet device's connection to any port of this machine to `127.0.0.1:<port>`: the backend (5000), the web UI (5173) and 8213 answer devices on the tailnet, not only the published ts.net name. Measured with Tailscale 1.106.3: connections to the machine's tailnet IPv4 and IPv6 addresses both arrive at 127.0.0.1, and a listener only on 127.0.0.2 or ::1 is not reached. So:

- The page and its secret live on 127.0.0.2 (or ::1), which tailscaled does not reach.
- While a userspace tailscaled runs, the backend counts a request from 127.0.0.1 as this machine only when it addressed one of the machine's local names (localhost, a loopback or own LAN address, `<hostname>.local`). A browser on another device addresses the tailnet IP or name, and is then neither this machine nor the local network; it needs Network Access set to Internet, and the key where the key is set. `GUAARDVARK_LOOPBACK_HOST_CHECK`: unset follows tailscaled, `1` always, `0` never. The Host header is the client's own claim, so this stops browsers, not a program on a tailnet device that forges it.
- To keep tailnet devices to the phone door alone, limit them to port 443 of this machine in the tailnet policy (Tailscale admin console, Access controls), for example a grant with `"dst": ["<this machine>"]` and `"ip": ["tcp:443"]` for the phones. `tailscale serve` answers on 443, so paired phones keep working and every other port is closed to them. Other machines that reach this one over Tailscale (another Guaardvark syncing through the Interconnector, SSH) need their own grant.

## Network Access

Guaardvark's Network Access setting (Settings) decides where phones can reach the machine. The service reads it from the backend on 127.0.0.1 every three seconds and applies it without a restart:

| Network Access | Home network (8211) | Away from home (Tailscale, 8213) | tailscaled |
|---|---|---|---|
| This machine only | refused | refused | stopped |
| Local network | works | refused | stopped |
| Internet | works | works | running again if you had turned it on |

A refused phone gets HTTP 403 with code `network_access_device_refused` and a sentence saying why; a live connection through a door that closes is closed (code 4403). Until the backend has answered once, every phone request gets 503 (`network_access_unknown`); after that, a backend that stops answering leaves the last setting in force. A Guaardvark without the setting counts as Internet. Below Internet the page at the machine refuses Install, Start, Sign in, Publish and Sign out for Tailscale with the reason, and its QR code carries only the addresses the setting leaves open.

Requests passed to the backend carry the phone's address in `X-Forwarded-For` (when the machine has an API key), so the backend's own Network Access rule sees the phone, not this service.

## Running it by hand

```
bash plugins/remote_access/scripts/start.sh    # then open http://127.0.0.2:8212/ (127.0.0.1:8212 sends you there)
bash plugins/remote_access/scripts/stop.sh
```

The scripts use the install they sit in: its Python environment, its `.env` (the machine key) and its backend port. `GUAARDVARK_REMOTE_PROXY_PORT`, `GUAARDVARK_REMOTE_ADMIN_PORT` and `GUAARDVARK_REMOTE_LOOPBACK_PORT` move the three ports (set them for the backend too, which reads the admin port), `GUAARDVARK_REMOTE_PAGE_HOST` names the loopback address for the page, `GUAARDVARK_REMOTE_DATA` moves the data folder, and `GUAARDVARK_REMOTE_LAN=0` starts no home-network listener, for Tailscale-only use.

## Tests

```
backend/venv/bin/python -m pytest backend/tests/remote_access
```

They need `pytest-asyncio`, and follow the backend suite's rule on `DATABASE_URL` (see CONTRIBUTING.md).

## The QR code

`guaardvark://pair?v=2&c=<code>&n=<machine name>&f=<fingerprint>&l=<https LAN URL>…&r=<Tailscale URL>`. The code works once, for five minutes; showing a new code or hiding the page's code cancels the one before. `f` is the SHA-256 of the home-network certificate; the app accepts only that certificate at the `l` addresses. Deleting `data/tls` makes a new certificate, after which every phone has to scan again; each phone's entry keeps the fingerprint it was paired with, and the page names the phones whose fingerprint is no longer the machine's.

`guaardvark://away?v=1&n=<machine name>&r=<Tailscale URL>&f=<fingerprint>` is the second code, on the Away card once the machine publishes on Tailscale. It is for a phone paired before that: it carries no pairing code and makes no new phone. The app adds `r` to the machine it already holds after `POST /api/remote-access/phone/prove` at that address has answered its nonce with HMAC-SHA256 keyed by the SHA-256 of the phone's own token (`{"phone": SHA-256("gvremote-phone:" + that digest), "nonce": …}` in, `{"proof": …}` out), so the token is never sent to an address that is not the machine.

## Running code from a phone

Off for each phone until "Allow running code" is turned on for it on the page. `code_routes.py` is the list of what is held back: routes that run code, install programs or packages, write code to disk, change the network setting, show the agent's desktop, or read files outside Guaardvark's own folders. Every other write route of the backend is in `phone_safe_writes.txt`. A write under `/api/` that is in neither is held back too, with the reason that nobody has checked it yet, so a route a newer Guaardvark gains is never open to phones by default. Downloading a model from one of Guaardvark's catalogues and starting a research run are open: they run nothing the phone supplies, and Network Access already decides whether anything is downloaded.

Reads pass unless `code_routes.py` holds them. `phone_safe_reads.txt` lists the reads that were looked at; a read that is not listed still passes, so that a page a newer Guaardvark adds loads on the phone, and the audit below is what names it.

Messages on the live connection follow the same rule as writes. `HELD_EVENTS` wait for the switch, `SAFE_EVENTS` pass, and an event in neither is held back until it has been read. Attachments go where their event went, and a binary frame no event announced is dropped, on a websocket and over long-polling alike.

An extension's reads pass (`extensions/<id>/`). Its writes pass only when its `extension.json` lists them:

```
"phone_safe_writes": ["POST /api/sample/jobs", "POST /api/sample/jobs/<job_id>/cancel"]
```

A line counts only under that extension's own `url_prefixes`, and a rule in `code_routes.py` still comes first. A write that is not listed answers that its extension has not listed it.

```
GUAARDVARK_ROOT="$PWD" PYTHONPATH=plugins/remote_access backend/venv/bin/python -m gvremote.route_audit
```

Run from the Guaardvark folder (`--backend http://127.0.0.1:<port>` when the backend is not on 5000), it compares the running Guaardvark with the lists: routes from the backend's `/api/routes`, events from the `@socketio.on` handlers in the checkout's source. It exits 1 on a write, read or event that is neither held back nor listed, and on a line or event the backend no longer has. Run it after updating Guaardvark. For each one it names as unclassified, add a rule with its reason to `code_routes.py`, or the line to the list after reading what the route does. Remove what it names as stale. It prints the writes of other extensions that are held back and does not fail on them. `backend/tests/remote_access/test_route_audit.py` runs the same comparison when a backend answers, and `test_code_gate.py` beside it holds the examples. Extension manifests are read from `extensions/*/extension.json` in this install. A change that adds a backend route or a Socket.IO event also classifies it here.

## Logs

The service log (`logs/remote_access.log`) and `data/tailscaled.log` are appended to while their program runs. One over 5 MB is set aside as `<name>.1` the next time that program starts, replacing the one before.
