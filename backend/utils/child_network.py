"""Network Access for programs Guaardvark starts.

The process guard (network_access_guard) sees only the Python process it is
installed in. A program started from it (ComfyUI, Audio Foundry, an MCP server,
pip, git) opens sockets of its own, so it gets two things instead:

- a refusal before it starts when its whole job needs a network the mode does
  not reach: ``na.require_mode(...)`` at the call site;
- for a program that may download on its own while it works, the environment
  from :func:`offline_env`. When the mode is not ``internet`` it points the
  standard proxy variables at a closed port on this machine, so the HTTP
  clients that honour them (requests, urllib, httpx, aiohttp with trust_env,
  pip, git, curl, wget, npm) fail at once instead of reaching out. Loopback is
  left out of the proxy, and in ``local`` the local network too. pip, npm and
  the Hugging Face clients are also told to stay offline.

A program reads its environment once, so a mode change reaches it at its next
start. A client that ignores the proxy variables (a raw socket, a native
library, Ollama's own pulls) is not covered; those are refused before they
start or stopped when the mode drops.

scripts/lib/network_access.sh repeats these values for shell scripts;
backend/tests/test_child_network.py holds the two in step.
"""

from __future__ import annotations

from typing import Dict, Optional

from backend.utils import network_access as na

# Port 9 (discard) on loopback: nothing listens there, so a proxied request is
# refused at once. The desktop app points its spellcheck download at the same.
CLOSED_PROXY = "http://127.0.0.1:9"

LOOPBACK_NO_PROXY = ("localhost", "127.0.0.1", "::1")
# The local network as Network Access defines it. requests and curl accept
# CIDR ranges in NO_PROXY; urllib matches names and suffixes only.
LOCAL_NO_PROXY = (".local", ".lan", ".home.arpa", ".internal",
                  "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")

PROXY_NAMES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")

OFFLINE_FLAGS = {
    "PIP_NO_INDEX": "1",
    "npm_config_offline": "true",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
}


def no_proxy_for(mode: str) -> str:
    hosts = list(LOOPBACK_NO_PROXY)
    if mode == na.LOCAL:
        hosts += LOCAL_NO_PROXY
    return ",".join(hosts)


def offline_env(mode: Optional[str] = None) -> Dict[str, str]:
    """Variables to add to a child's environment for ``mode`` (the current
    mode when None). Empty for ``internet``."""
    mode = na.get_mode() if mode is None else mode
    if mode == na.INTERNET:
        return {}
    env: Dict[str, str] = {}
    for name in PROXY_NAMES:
        env[name] = env[name.lower()] = CLOSED_PROXY
    env["NO_PROXY"] = env["no_proxy"] = no_proxy_for(mode)
    env.update(OFFLINE_FLAGS)
    return env


def child_env(base: Optional[Dict[str, str]] = None, mode: Optional[str] = None) -> Dict[str, str]:
    """``base`` (os.environ when None) with :func:`offline_env` on top."""
    import os

    env = dict(os.environ if base is None else base)
    env.update(offline_env(mode))
    return env
