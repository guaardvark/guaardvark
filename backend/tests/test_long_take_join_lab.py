"""The join lab script (scripts/long_take_join_lab.py), with the app stood in
for: what it asks before spending the GPU, what it sends per variant, and what
it writes. Nothing renders; the "renders" are one synthetic clip."""
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

from backend.services import long_shot, long_take_seams as lts  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed to write the clips")
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "long_take_join_lab.py"
W, H, PID = 256, 144, "ls_0123456789ab"


@pytest.fixture(scope="module")
def lab():
    spec = importlib.util.spec_from_file_location("long_take_join_lab_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    rng = np.random.default_rng(1)
    small = rng.integers(0, 255, (H // 8, W * 3 // 8, 3), dtype=np.uint8)
    world = cv2.resize(small, (W * 3, H), interpolation=cv2.INTER_CUBIC)
    path = tmp_path_factory.mktemp("lab") / "render.mp4"
    out = lts._Writer(str(path), W, H, 16)
    for i in range(49):
        out.write(world[:, 4 * i:4 * i + W])
    out.close("the test clip")
    return path


class FakeApp:
    """Answers the calls the lab makes, as the backend would for one take."""
    base = "http://backend.invalid"

    def __init__(self, clip, fail=(), kept=None):
        self.clip, self.fail, self.kept = clip, set(fail), dict(kept or {})
        self.calls, self.patches = [], []
        self.status, self.settings = None, {}

    def call(self, method, path, body=None, timeout=120):
        self.calls.append((method, path))
        if (method, path) == ("GET", "/api/long-shot"):
            return {"joins": long_shot.join_setting_ranges(), "lightning_installed": True,
                    "limits": {"lengths": [{"duration_s": 10.0, "estimates": {
                        "16:9": {"quick": {"lightx2v-4": {"seconds": 200}}}}}]}}
        if (method, path) == ("POST", "/api/long-shot"):
            self.status, self.created = "planned", body
            return {"id": PID, "status": "running"}
        if path.endswith("/keyframes"):
            self.status = "keyframes_ready"
            return {}
        if method == "PATCH":
            self.patches.append(body["settings"])
            self.settings = body["settings"]
            return {}
        if path.endswith("/segments"):
            lead = self.settings.get("pin_lead_frames")
            self.status = "failed" if "lead" in self.fail and lead else "done"
            return {}
        if method == "GET":
            return {"id": PID, "status": self.status, "error": "ComfyUI said no" if self.status == "failed" else None,
                    "duration_s": 10.0, "settings": {"seed": 1234, "width": W, "height": H, **self.kept},
                    "estimate": {"seconds": 200}, "final_url": f"/api/long-shot/{PID}/file/final.mp4",
                    "raw_url": f"/api/long-shot/{PID}/file/raw.mp4", "seams": {"rows": []},
                    "render": {"seam_frames": [16, 32], "seconds": 12.0},
                    "plan": {"move": "push_in", "keyframes": [{"index": 0, "status": "done", "url": None}]}}
        raise AssertionError(f"unexpected call {method} {path}")

    def download(self, url, dst):
        shutil.copyfile(self.clip, dst)
        return dst


def _args(lab, tmp_path, *extra):
    import argparse
    ns = argparse.Namespace(url="", take="", brief=lab.DEFAULT_BRIEF, duration=10.0, size="quick", ratio="16:9",
                            seed=1234, only="", skip="", post_on="", out=str(tmp_path / "out"), offline="", seams="")
    for key, value in zip(extra[::2], extra[1::2]):
        setattr(ns, key, value)
    return ns


def test_every_variant_asks_for_settings_the_take_accepts(lab):
    names = [name for name, _, _ in lab.GPU_VARIANTS + lab.CPU_VARIANTS]
    assert len(set(names)) == len(names) and names[0] == "baseline" and lab.GPU_VARIANTS[0][2] == {}
    assert set(lab.JOIN_KEYS) == set(long_shot.JOIN_SETTINGS)
    for _, _, settings in lab.GPU_VARIANTS + lab.CPU_VARIANTS:
        checked = dict(long_shot.default_settings())
        long_shot._store_join_settings(checked, {k: v for k, v in settings.items() if k != "window"})
        long_shot._window(settings.get("window"))
        assert set(settings) <= set(lab.JOIN_KEYS) | {"window"}
    # The CPU variants only use what runs after the render.
    assert all(set(s) <= {"detail_sigma", "join_repair_frames"} for _, _, s in lab.CPU_VARIANTS)


def test_chosen_keeps_the_baseline_and_refuses_unknown_names(lab):
    gpu, cpu = lab.chosen("", "")
    assert gpu == [name for name, _, _ in lab.GPU_VARIANTS] and cpu == [name for name, _, _ in lab.CPU_VARIANTS]
    assert lab.chosen("pin_soft,post_repair", "") == (["baseline", "pin_soft"], ["post_repair"])
    assert lab.chosen("pin_soft", "") == (["baseline", "pin_soft"], [])
    gpu, cpu = lab.chosen("", "baseline,lead3,post_detail")
    assert "baseline" in gpu and "lead3" not in gpu and cpu == ["post_repair", "post_detail_repair"]
    with pytest.raises(lab.LabError):
        lab.chosen("sharper", "")


def test_nothing_is_rendered_without_a_yes(lab, clip, tmp_path):
    app, said = FakeApp(clip), []
    for answer in ("", "y", "no"):
        assert lab.run_lab(app, _args(lab, tmp_path), ask=lambda _q: answer, say=said.append) == 1
    assert {call for call in app.calls} == {("GET", "/api/long-shot")}
    assert not (tmp_path / "out").exists()
    # The time it is about to spend is named before the question.
    assert any("12 variants" in line for line in said) and any("40 min" in line for line in said)

    def closed(_q):
        raise EOFError

    assert lab.run_lab(app, _args(lab, tmp_path), ask=closed, say=said.append) == 1


def test_lab_renders_each_variant_with_the_other_settings_off(lab, clip, tmp_path):
    app, said = FakeApp(clip, fail={"lead"}), []
    args = _args(lab, tmp_path, "only", "baseline,pin_soft,lead3,window_overlap40,post_repair")
    assert lab.run_lab(app, args, ask=lambda _q: "yes", say=said.append) == 0
    assert app.created["settings"] == {"aspect_ratio": "16:9", "size": "quick", "seed": 1234,
                                       "speed_profile": "lightx2v-4"}
    off = {key: None for key in long_shot.JOIN_SETTINGS}
    assert app.patches == [
        {**off, "seam_report": "extended"},
        {**off, "pin_strength": 0.7, "seam_report": "extended"},
        {**off, "pin_lead_frames": 3, "seam_report": "extended"},
        {**off, "window": {"overlap": 40}, "seam_report": "extended"},
        {**off, "window": None, "seam_report": "basic"},         # the take is left as it was: everything off
    ]
    out = tmp_path / "out"
    result = json.loads((out / "metrics.json").read_text())
    rows = {row["name"]: row for row in result["variants"]}
    assert list(rows) == ["baseline", "pin_soft", "lead3", "window_overlap40", "post_repair"]
    assert rows["lead3"]["error"] == "ComfyUI said no" and "video" not in rows["lead3"]
    assert rows["post_repair"]["from"] == "baseline" and result["seams"] == [16, 32]
    for name in ("baseline", "pin_soft", "window_overlap40", "post_repair"):
        assert (out / f"{name}.mp4").is_file() and (out / f"sheet_{name}.png").is_file()
        assert rows[name]["metrics"]["summary"]["joins"] == 2
    assert (out / "baseline_raw.mp4").is_file() and (out / "join_0016.png").is_file()
    page = (out / "index.html").read_text()
    assert "ComfyUI said no" in page and "sheet_pin_soft.png" in page and "join_0032.png" in page


def test_lab_can_use_a_take_that_has_its_keyframes(lab, clip, tmp_path):
    app, said = FakeApp(clip), []
    app.status = "keyframes_ready"
    args = _args(lab, tmp_path, "take", PID, "only", "baseline", "skip", "post_detail,post_repair,post_detail_repair")
    assert lab.run_lab(app, args, ask=lambda _q: "yes", say=said.append) == 0
    assert ("POST", "/api/long-shot") not in app.calls and ("POST", f"/api/long-shot/{PID}/keyframes") not in app.calls
    assert any("video is replaced" in line for line in said)


def test_lab_stops_when_the_backend_predates_the_settings(lab, clip, tmp_path):
    app = FakeApp(clip)
    app.call = lambda method, path, body=None, timeout=120: {"long_shots": []}
    with pytest.raises(lab.LabError, match="restart the app"):
        lab.run_lab(app, _args(lab, tmp_path), ask=lambda _q: "yes", say=lambda _line: None)


def test_offline_makes_the_cpu_variants_from_any_mp4(lab, clip, tmp_path):
    out = tmp_path / "offline"
    assert lab.main(["--offline", str(clip), "--seams", "16,32", "--out", str(out), "--skip", "post_detail_repair"]) == 0
    result = json.loads((out / "metrics.json").read_text())
    assert [row["name"] for row in result["variants"]] == ["baseline", "post_detail", "post_repair"]
    assert (out / "index.html").is_file() and (out / "sheet_post_detail.png").is_file()
    assert lab.main(["--offline", str(clip), "--out", str(out)]) == 2          # no joins named
    assert lab.main(["--list"]) == 0


def test_lab_keeps_and_puts_back_a_takes_own_settings(lab, clip, tmp_path):
    kept = {"window": {"length": 61}, "pin_strength": 0.8, "seam_report": "basic"}
    app = FakeApp(clip, kept=kept)
    args = _args(lab, tmp_path, "only", "baseline,window_overlap40", "take", PID)
    assert lab.run_lab(app, args, ask=lambda _q: "yes", say=lambda _line: None) == 0
    off = {key: None for key in long_shot.JOIN_SETTINGS}
    assert app.patches == [
        {**off, "seam_report": "extended"},                                   # its own window is kept
        {**off, "window": {"length": 61, "overlap": 40}, "seam_report": "extended"},
        {**off, "pin_strength": 0.8, "seam_report": "basic", "window": {"length": 61}},
    ]
