"""The machine's own API key, read where Guaardvark keeps it. It never leaves this process
except in requests to the backend on 127.0.0.1."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

KEY_NAME = "GUAARDVARK_API_KEY"


class MachineKey:
    """Reads GUAARDVARK_API_KEY from Guaardvark's .env, again whenever the file changes, so a key
    created or replaced in Settings applies without restarting this service. Without a known
    Guaardvark folder it uses the environment the service was started with."""

    def __init__(self, guaardvark_root: Optional[Path], environ=None):
        self._env_file = guaardvark_root / ".env" if guaardvark_root else None
        self._environ = os.environ if environ is None else environ
        self._stamp: Optional[tuple[float, int]] = None
        self._value = ""

    def get(self) -> str:
        if self._env_file is None:
            return (self._environ.get(KEY_NAME) or "").strip()
        try:
            st = self._env_file.stat()
        except OSError:
            return (self._environ.get(KEY_NAME) or "").strip()
        stamp = (st.st_mtime, st.st_size)
        if stamp != self._stamp:
            self._value = _read(self._env_file)
            self._stamp = stamp
        return self._value


def _read(path: Path) -> str:
    value = ""
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("export "):
                line = line[7:].lstrip()
            if line.startswith(KEY_NAME + "="):
                value = line.split("=", 1)[1].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
    except OSError:
        pass
    return value
