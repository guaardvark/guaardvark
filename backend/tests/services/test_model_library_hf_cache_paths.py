"""A Hugging Face cache file that is cached comes back as a Path.

cached_path gives a str. _entry_file_paths passed it on, and Settings ›
Manage models then failed for every model with "'str' object has no attribute
'is_dir'" as soon as one hf_cache entry (EVA02-CLIP for PuLID) was on disk.
Scratch files; nothing is downloaded.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import model_library as ml
from backend.services import video_model_registry as vmr

EVA = "eva02-clip"


@pytest.fixture
def cached_eva(monkeypatch, tmp_path):
    entry = vmr.VIDEO_MODEL_REGISTRY[EVA]
    name = entry["files"][0]["src"]
    file = tmp_path / "hub" / name
    file.parent.mkdir(parents=True)
    file.write_bytes(b"\0" * 16)
    monkeypatch.setattr("backend.services.local_weights.cached_path",
                        lambda repo, filename, cache_dir=None: str(file) if filename == name else None)
    monkeypatch.setattr(vmr, "expect_size", lambda path, size: None)
    return file


def test_a_cached_hf_file_is_a_path(cached_eva):
    paths = [path for _name, path in vmr._entry_file_paths(vmr.VIDEO_MODEL_REGISTRY[EVA])]

    assert paths == [cached_eva]
    assert all(isinstance(p, Path) for p in paths)


def test_the_library_can_walk_a_cached_hf_file(cached_eva):
    found = ml._file_ids(ml._entry_paths(EVA))

    assert sum(found.values()) == 16


def test_an_uncached_hf_file_stays_none(monkeypatch):
    monkeypatch.setattr("backend.services.local_weights.cached_path",
                        lambda repo, filename, cache_dir=None: None)

    assert [p for _n, p in vmr._entry_file_paths(vmr.VIDEO_MODEL_REGISTRY[EVA])] == [None]
