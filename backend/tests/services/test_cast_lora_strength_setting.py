"""The saved Character LoRA strength reaches Cast renders made in a worker thread.

Batch images render in the ``batch-image-worker`` thread, which has no app
context. The strength lookup used to fail there without a word and every Cast
render took the family default (issue #585).
"""
import logging
import sys
import types

import flask
import pytest

from backend.services import cast_lock
from backend.services.cast_lock import DEFAULT_ZIMAGE_STRENGTH, resolve_lora_strength


class _Row:
    def __init__(self, value):
        self.value = value


def _fake_setting_model(values):
    """A SystemSetting stand-in whose query works only inside an app context,
    as Flask-SQLAlchemy's does."""

    class _Query:
        def __init__(self, key=None):
            self._key = key

        def filter_by(self, key):
            return _Query(key)

        def first(self):
            v = values.get(self._key)
            return None if v is None else _Row(v)

    class _AppBoundQuery:
        def __get__(self, obj, owner):
            if not flask.has_app_context():
                raise RuntimeError("Working outside of application context.")
            return _Query()

    class _Model:
        query = _AppBoundQuery()

    return _Model


@pytest.fixture
def saved(monkeypatch):
    values = {}
    import backend.models as models
    monkeypatch.setattr(models, "SystemSetting", _fake_setting_model(values), raising=False)
    app = flask.Flask("strength-test")
    fake_app_module = types.ModuleType("backend.app")
    fake_app_module.get_or_create_app = lambda: app
    monkeypatch.setitem(sys.modules, "backend.app", fake_app_module)
    return values, app


def test_saved_strength_is_used_outside_an_app_context(saved):
    values, _ = saved
    values["character_lora_strength_zimage"] = "0.5"
    assert not flask.has_app_context()
    assert resolve_lora_strength("zimage-turbo") == 0.5


def test_saved_strength_is_used_inside_an_app_context(saved):
    values, app = saved
    values["character_lora_strength_sdxl"] = "0.4"
    with app.app_context():
        assert resolve_lora_strength("sdxl") == 0.4


def test_nothing_saved_gives_the_family_default(saved):
    assert resolve_lora_strength("zimage-turbo") == DEFAULT_ZIMAGE_STRENGTH


def test_a_failed_read_is_logged_and_gives_the_default(saved, caplog):
    values, _ = saved
    values["character_lora_strength_zimage"] = "not a number"
    with caplog.at_level(logging.WARNING, logger=cast_lock.__name__):
        assert resolve_lora_strength("zimage-turbo") == DEFAULT_ZIMAGE_STRENGTH
    assert "character_lora_strength_zimage" in caplog.text


def test_a_process_without_the_app_reads_no_setting(monkeypatch):
    monkeypatch.delitem(sys.modules, "backend.app", raising=False)
    assert resolve_lora_strength("zimage-turbo") == DEFAULT_ZIMAGE_STRENGTH
