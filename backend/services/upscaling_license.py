"""Commercial-safe models for the upscaling plugin.

The plugin is its own process and keeps its model table
(plugins/upscaling/service/model_manager.py), licence records included. Its
model list returns them, and the backend, the only caller the plugin
answers, decides here with backend/services/model_license.py like every
other gate.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from backend.services import model_license

FACE_ENHANCE_LABEL = "Face Enhancement (GFPGAN v1.4)"


def _rows(models: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    rows = list(models.get("downloaded") or []) + list(models.get("available") or [])
    return {str(r.get("name")): r for r in rows if isinstance(r, dict) and r.get("name")}


def _model_pair(models: Dict[str, Any], name: str):
    row = _rows(models).get(name) or {}
    return {"license": row.get("license")}, name


def _face_enhance_pairs(models: Dict[str, Any]):
    licences = (models.get("face_enhance") or {}).get("licenses")
    if not isinstance(licences, list) or not licences:
        licences = [None]
    return [({"license": lic}, FACE_ENHANCE_LABEL) for lic in licences]


def license_entries():
    """``(entry, name)`` for every model the running upscaling plugin lists and
    for Face Enhancement, as the gates hand them to model_license. Raises
    while the plugin is stopped: its table is only readable through its model
    list, and "not readable" must not read as "no such model"."""
    from backend.services import upscale_supervisor

    models = upscale_supervisor.get_supervisor()._models()
    if not models:
        raise RuntimeError("the upscaling plugin is not listing its models")
    for name in _rows(models):
        yield _model_pair(models, name)
    if isinstance(models.get("face_enhance"), dict):
        yield from _face_enhance_pairs(models)


def model_block_reason(models: Dict[str, Any], name: str) -> Optional[str]:
    """Why Commercial-safe models refuses the upscaling model ``name``, or None.

    A model the list does not hold a licence for (a file dropped into the
    models folder by hand, or a plugin that predates the records) is
    "unknown", like any other model without one.
    """
    return model_license.commercial_block_reason(*_model_pair(models, name))


def face_enhance_block_reason(models: Dict[str, Any]) -> Optional[str]:
    """Why Commercial-safe models refuses Face Enhancement, or None."""
    return model_license.first_block_reason(_face_enhance_pairs(models))


def install_block_reason(models: Dict[str, Any], name: str) -> Optional[str]:
    """model_block_reason, or Face Enhancement's when ``name`` is its Install."""
    if name == (models.get("face_enhance") or {}).get("name"):
        return face_enhance_block_reason(models)
    return model_block_reason(models, name)


def request_block_reason(models: Dict[str, Any], payload: Dict[str, Any]) -> Optional[str]:
    """Why Commercial-safe models refuses an upscale request, or None.

    ``payload`` is the request about to go to the plugin. One that names no
    model would run the plugin's default; when that default is refused and
    another installed model is not, the payload is given that model instead,
    so an unnamed request still upscales. A named model is never replaced.
    """
    if not model_license.commercial_safe_enabled() or not models:
        return None
    if _truthy(payload.get("face_enhance")):
        blocked = face_enhance_block_reason(models)
        if blocked:
            return blocked
    name = payload.get("model")
    if name:
        return model_block_reason(models, str(name))
    installed = [str(r.get("name")) for r in models.get("downloaded") or [] if r.get("name")]
    default = models.get("request_default") or models.get("default_model")
    if default not in installed:
        default = installed[0] if installed else default
    if not default:
        return None
    blocked = model_block_reason(models, default)
    if not blocked:
        return None
    usable = next((n for n in installed if not model_block_reason(models, n)), None)
    if usable is None:
        return blocked
    payload["model"] = usable
    return None


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


def with_license_fields(models: Dict[str, Any]) -> Dict[str, Any]:
    """The plugin's model list with license_info, commercial_blocked and
    commercial_block_reason on every row and on Face Enhancement."""
    if not isinstance(models, dict):
        return models
    out = dict(models)
    for key in ("downloaded", "available"):
        out[key] = [
            {**row, **model_license.license_fields(*_model_pair(models, str(row.get("name"))))}
            if isinstance(row, dict) else row
            for row in models.get(key) or []
        ]
    face = models.get("face_enhance")
    if isinstance(face, dict):
        reason = face_enhance_block_reason(models)
        out["face_enhance"] = {**face, **model_license.block_fields(reason)}
    return out
