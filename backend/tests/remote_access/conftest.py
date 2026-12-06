"""Makes the Remote Access service importable as `gvremote`, the way its start script runs it."""
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[3] / "plugins" / "remote_access"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))
