# Enable backend as a package for tests and expose Socket.IO instance
import os

# ONNX Runtime reports usage to Microsoft unless told not to: a device id, this
# interpreter's path, the CPU and OS, and the file name of each model it loads.
# It reads the switch when the library starts, and piper, docling and the intent
# model all pull it in, so it is set here for any process that did not come
# through start.sh, and for everything those processes launch.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

import warnings  # noqa: E402

# `python -m backend.services.hardware_policy <key>` is a documented command and
# the installers call it. Importing this package can already have loaded that
# module (backend.config asks it for the default chat model when Ollama offers
# none), and runpy then warns about running it again as __main__. It holds only
# pure functions, so the second copy is harmless.
warnings.filterwarnings(
    "ignore",
    message=r"'backend\.services\.hardware_policy' found in sys\.modules",
    category=RuntimeWarning,
)

from .no_netrc import install as _install_no_netrc  # noqa: E402

# Before anything opens a connection: no request this process makes sends a
# ~/.netrc login (see backend/no_netrc.py).
_install_no_netrc()

from .nltk_data import install as _install_nltk_data  # noqa: E402

# Before anything imports nltk: it reads its data from a folder only this
# account can write to (see backend/nltk_data.py).
_install_nltk_data()

from .socketio_events import socketio  # noqa: E402
