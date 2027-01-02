"""HDR clips get the color table that brings them to standard range; other clips are left alone."""
from pathlib import Path

import pytest

etree = pytest.importorskip("lxml.etree")

from mlt import hdr  # noqa: E402
from mlt import timeline_compose  # noqa: E402
from mlt.frame_math import FrameRate  # noqa: E402
from mlt.mlt_parser import ProjectProfile  # noqa: E402


def _services(tmp_path, monkeypatch, transfer, preset="desaturate"):
    monkeypatch.setattr(hdr, "transfer_of", lambda source: transfer)
    out = tmp_path / "p.mlt"
    timeline_compose.compose_arrangement(
        [{"source_path": "/clips/a.mp4", "timeline_start": 0, "timeline_end": 1, "source_in": 0, "source_out": 1,
          "filter_preset": preset}], None, out,
        ProjectProfile(frame_rate=FrameRate(30, 1), width=1280, height=720))
    filters = etree.parse(str(out)).findall(".//chain/filter")
    return [{p.get("name"): p.text for p in f} for f in filters]


@pytest.mark.parametrize("transfer", ["arib-std-b67", "smpte2084"])
def test_an_hdr_clip_is_converted_before_its_filters(tmp_path, monkeypatch, transfer):
    first, second = _services(tmp_path, monkeypatch, transfer)
    assert first["mlt_service"] == "avfilter.lut3d" and second["mlt_service"] == "avfilter.hue"
    table = Path(first["av.file"])
    assert table.parent == tmp_path and table.read_text().startswith("LUT_3D_SIZE 33\n")


@pytest.mark.parametrize("transfer", ["bt709", "unknown", ""])
def test_other_clips_are_left_alone(tmp_path, monkeypatch, transfer):
    assert _services(tmp_path, monkeypatch, transfer, preset="none") == []
    assert not list(tmp_path.glob("*.cube"))


def test_a_file_that_cannot_be_read_names_no_curve(tmp_path):
    assert hdr.transfer_of(tmp_path / "missing.mp4") == ""


def test_without_citizen_cane_the_clip_still_renders(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(hdr, "_CANE_HDR", tmp_path / "gone.py")
    assert _services(tmp_path, monkeypatch, "arib-std-b67", preset="none") == []
    assert "Citizen Cane is not installed" in caplog.text


def test_both_modules_name_the_same_curves():
    assert set(hdr.TRANSFERS) == set(hdr._cane().TRANSFERS)
