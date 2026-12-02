"""What to tell the user when a voice backend's package does not import.

``import kokoro`` raises ImportError both when kokoro is missing and when it is
installed but one of its own imports breaks (observed: a torchvision built for
another torch made transformers fail to import AlbertModel). Reporting both as
"not installed" sends the user to reinstall a package that is there.
"""
from __future__ import annotations

import importlib.util
import logging

logger = logging.getLogger(__name__)

MAX_DETAIL = 400


def import_failure(module: str, package: str, error: ImportError, missing_hint: str) -> RuntimeError:
    """The RuntimeError to raise for ``error`` from importing ``module``.

    ``module`` is the top-level import name, ``package`` the name the user
    installs. When the module is not on the path at all, the message is the
    usual not-installed one with ``missing_hint``; otherwise it carries the
    real import error, and the full traceback goes to the log.
    """
    try:
        present = importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        present = False
    if not present:
        return RuntimeError(f"{package} package not installed. {missing_hint}")
    logger.warning("%s is installed but failed to import", package, exc_info=error)
    detail = f"{type(error).__name__}: {error}"
    if len(detail) > MAX_DETAIL:
        detail = detail[:MAX_DETAIL] + "..."
    return RuntimeError(
        f"{package} is installed in the Audio Foundry environment but failed to import: {detail}"
    )
