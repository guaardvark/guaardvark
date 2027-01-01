"""Shared fixtures.

The tests run under Guaardvark's backend Python (jsonschema, flask, transformers, pytest), like
tools/check.py. That Python has no skia, so tests marked `render` skip there, and
test_render_bridge.py runs them under a Python that has the render dependencies: CANE_TEST_PYTHON,
the pack's .venv or, in a git worktree, the main checkout's .venv. Under a Python that has both
skia and pytest they simply run.
"""
import copy
import http.server
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cane.style import STYLES_DIR, load_style  # noqa: E402

FFMPEG = shutil.which(os.environ.get("CANE_FFMPEG", "ffmpeg"))
FFPROBE = shutil.which(os.environ.get("CANE_FFPROBE", "ffprobe"))
RENDER_DEPS = ("skia", "uharfbuzz", "numpy")
HAVE_RENDER_DEPS = all(importlib.util.find_spec(m) for m in RENDER_DEPS)

# A small vertical frame and a small wide one: every size in a style scales with the export.
TINY = {"w": 180, "h": 320, "fps": 30, "codec": "libx264", "crf": 12, "preset": "veryfast", "pix_fmt": "yuv420p"}
TINY_EXPORTS = {"tiny": TINY, "tiny60": {**TINY, "fps": 60}, "tiny-wide": {**TINY, "w": 320, "h": 180}}


def _has_render_deps(python: str) -> bool:
    try:
        return subprocess.run([python, "-c", "import " + ", ".join(RENDER_DEPS)], capture_output=True,
                              timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _render_python():
    if os.environ.get("CANE_TEST_PYTHON"):
        return os.environ["CANE_TEST_PYTHON"]
    if HAVE_RENDER_DEPS:
        return sys.executable
    candidates = [ROOT / ".venv" / "bin" / "python"]
    try:  # in a worktree the .venv sits in the main checkout
        common = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, timeout=20).stdout.strip()
        if common:
            candidates.append(Path(common).parent / ".venv" / "bin" / "python")
    except (OSError, subprocess.TimeoutExpired):
        pass
    for c in candidates:
        if c.is_file() and _has_render_deps(str(c)):
            return str(c)
    return None


RENDER_PYTHON = _render_python()


def pytest_configure(config):
    config.addinivalue_line("markers", "render: needs skia, uharfbuzz, numpy and ffmpeg in this Python")
    config.cane_bridge_summary = None


def pytest_collection_modifyitems(config, items):
    why = None
    if not HAVE_RENDER_DEPS:
        why = "the render dependencies (skia, uharfbuzz, numpy) are not in this Python"
    elif not (FFMPEG and FFPROBE):
        why = "ffmpeg and ffprobe are not installed"
    if why:
        for item in items:
            if item.get_closest_marker("render"):
                item.add_marker(pytest.mark.skip(reason=why))


def pytest_terminal_summary(terminalreporter, config):
    if config.cane_bridge_summary:
        terminalreporter.write_line(config.cane_bridge_summary)


# --------------------------------------------------------------------------- styles and edits

@pytest.fixture
def car_wash():
    return load_style(STYLES_DIR / "car-wash-infomercial.json")


@pytest.fixture
def sample_edit():
    return json.loads((ROOT / "examples" / "sample.edit.json").read_text(encoding="utf-8"))


@pytest.fixture
def edit_for(car_wash):
    """A minimal edit against the car wash style, built from shot durations."""
    def make(*durs, **extra):
        edit = {"schema": "gx.edit/1", "name": "t", "style": "car-wash-infomercial", "layout": [1080, 1920],
                "export": "short-1080p30", "shots": [{"src": "a.mp4", "dur": d} for d in durs]}
        edit.update(copy.deepcopy(extra))
        return edit
    return make


@pytest.fixture
def tiny_style(car_wash):
    """The car wash style with small export presets added and the punch-in off, so a render
    takes a fraction of a second and a shot shows its source unmoved."""
    style = copy.deepcopy(car_wash)
    style["gx_style"]["export"]["presets"].update(copy.deepcopy(TINY_EXPORTS))
    style["gx_style"]["camera"]["punch_in"] = {"on": "never"}
    return style


# --------------------------------------------------------------------------- footage

def ffmpeg(*args):
    subprocess.run([FFMPEG, "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


def ffprobe(path, entries, stream=None):
    cmd = [FFPROBE, "-v", "error", "-count_frames", "-show_entries", entries, "-of", "json", str(path)]
    if stream:
        cmd[3:3] = ["-select_streams", stream]
    return json.loads(subprocess.run(cmd, check=True, capture_output=True, text=True).stdout)


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    """Synthetic footage from ffmpeg's own generators, lossless so pixel values survive decoding.

    ramp.mov   64x36, 4 s at 30 fps; every pixel of frame N is gray level 2 * N, so a decoded
               frame says which source frame it is
    red.mov    320x180, solid red
    tall.mov, tall-red.mov, tall-green.mov   90x160, solid blue, red and green (half the tiny frame)
    halves.mov 320x180, left half red, right half blue
    card.png   a green still               tone.wav  6 s, 220 Hz, 48 kHz stereo
    junk.mp4   not a video at all
    """
    if not FFMPEG:
        pytest.skip("ffmpeg is not installed")
    d = tmp_path_factory.mktemp("media")
    png = ["-c:v", "png"]
    ffmpeg("-f", "lavfi", "-i", "color=black:size=64x36:rate=30:duration=4,format=rgb24,geq=r='2*N':g='2*N':b='2*N'",
           *png, d / "ramp.mov")
    ffmpeg("-f", "lavfi", "-i", "color=red:size=320x180:rate=30:duration=2,format=rgb24", *png, d / "red.mov")
    for name, color in (("tall.mov", "blue"), ("tall-red.mov", "red"), ("tall-green.mov", "0x00ff00")):
        ffmpeg("-f", "lavfi", "-i", f"color={color}:size=90x160:rate=30:duration=2,format=rgb24", *png, d / name)
    ffmpeg("-f", "lavfi", "-i", "color=black:size=320x180:rate=30:duration=2,format=rgb24,"
           "geq=r='255*lt(X,160)':g=0:b='255*gte(X,160)'", *png, d / "halves.mov")
    ffmpeg("-f", "lavfi", "-i", "color=0x00ff00:size=64x36,format=rgb24", "-frames:v", "1", d / "card.png")
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=6", "-ac", "2", d / "tone.wav")
    (d / "junk.mp4").write_bytes(b"this is not a video\n" * 20)
    return d


def decode(path, width, height, pix_fmt="rgb24"):
    """Every frame of a video as one array (frames, height, width, channels)."""
    import numpy as np
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", pix_fmt, "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 4 if pix_fmt == "rgba" else 3)


def level_db(path, start, end):
    """RMS level, in dBFS, of a stretch of a file's audio; -120 for digital silence."""
    import numpy as np
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-vn", "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
                         check=True, capture_output=True).stdout
    a = np.frombuffer(raw, np.int16)[int(start * 48000):int(end * 48000)].astype(float) / 32768
    assert len(a), f"no audio between {start} and {end} s"
    return float(20 * np.log10(max(1e-6, np.sqrt((a * a).mean()))))


def loudness(path):
    """(integrated LUFS, sample peak dBFS) as ffmpeg measures them."""
    r = subprocess.run([FFMPEG, "-nostats", "-i", str(path), "-af", "volumedetect,loudnorm=print_format=json",
                        "-f", "null", "-"], check=True, capture_output=True, text=True).stderr
    peak = float(r[r.index("max_volume:"):].split()[1])
    return float(json.loads(r[r.rindex("{"):r.rindex("}") + 1])["input_i"]), peak


@pytest.fixture
def tiny_edit(media):
    """An edit for tiny_style from (file name, seconds) pairs or whole shot dicts."""
    def make(*shots, **extra):
        specs = [dict(s) if isinstance(s, dict) else {"src": str(media / s[0]), "dur": s[1]} for s in shots]
        edit = {"schema": "gx.edit/1", "name": "t", "style": "car-wash-infomercial", "layout": [1080, 1920],
                "export": "tiny", "shots": specs}
        edit.update(copy.deepcopy(extra))
        return edit
    return make


# --------------------------------------------------------------------------- the sidecar, for real

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Sidecar:
    """`python -m cane.server` as its own process on a free port, with its own jobs folder."""

    def __init__(self, out_dir: Path, python: str, env=None):
        self.out_dir, self.python, self.extra = Path(out_dir), python, dict(env or {})
        self.port, self.proc, self.log = free_port(), None, None
        self.url = f"http://127.0.0.1:{self.port}"
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def start(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("CANE_") and k != "GUAARDVARK_ROOT"}
        env.update(CANE_PORT=str(self.port), CANE_OUT=str(self.out_dir), **self.extra)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.log = open(self.out_dir.parent / f"sidecar-{self.port}.log", "ab")
        self.proc = subprocess.Popen([self.python, "-m", "cane.server"], cwd=str(ROOT), env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"the sidecar exited with {self.proc.returncode}")
            try:
                if self.call("GET", "/health")[0] in (200, 503):
                    return self
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("the sidecar did not answer on its port")

    def call(self, method, path, body=None, *, raw=None, headers=None, timeout=30):
        """(status, parsed JSON) of one request; `body` is sent as application/json."""
        data, hdrs = raw, dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.url + path, data=data, headers=hdrs, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            text = e.read()
            try:
                return e.code, json.loads(text)
            except ValueError:
                return e.code, text

    def wait(self, job_id, states=("done", "failed", "cancelled", "interrupted"), timeout=120):
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.call("GET", f"/jobs/{job_id}")[1]
            if job["status"] in states:
                return job
            time.sleep(0.05)
        raise AssertionError(f"job {job_id} is still {job['status']} after {timeout} s")

    def job_pids(self):
        """Processes running one of this sidecar's jobs (python -m cane.job_run <its folder>)."""
        pids = []
        for p in Path("/proc").glob("[0-9]*"):
            try:
                cmd = (p / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if b"cane.job_run" in cmd and any(a.startswith(os.fsencode(str(self.out_dir))) for a in cmd):
                pids.append(int(p.name))
        return pids

    def job_groups(self):
        """How many jobs are really running: a job leads a process group that its forked workers share."""
        groups = set()
        for pid in self.job_pids():
            try:
                groups.add(os.getpgid(pid))
            except OSError:
                pass   # it ended between the two looks
        return groups

    def kill(self):
        """End the service the hard way, as a crash or an out-of-memory kill would. Its job is left running."""
        self.proc.kill()
        self.proc.wait(10)

    def stop(self):
        """End the service, then any job it left running: a job is its own process group."""
        import signal
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)
        for pid in self.job_pids():
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass  # a worker the job forked: it shares the job's group, not its own
        deadline = time.time() + 10
        while self.job_pids() and time.time() < deadline:
            time.sleep(0.02)
        if self.log:
            self.log.close()


@pytest.fixture(scope="module")
def sidecar(tmp_path_factory):
    """The real service. It runs under the render Python where there is one, so jobs can finish;
    otherwise under this Python, where everything but rendering still answers."""
    s = Sidecar(tmp_path_factory.mktemp("sidecar") / "jobs", RENDER_PYTHON or sys.executable).start()
    yield s
    s.stop()


class Listener:
    """A small HTTP server on 127.0.0.1 that keeps every JSON body posted to it: the address a
    job's `notify` names."""

    def __init__(self):
        seen, times = self.seen, self.times = [], []   # the bodies, and when each one came

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                times.append(time.monotonic())
                seen.append(body)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/told"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def wait_for(self, status, timeout=60):
        """The posts so far, once one with `status` has come."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if any(p["status"] == status for p in self.seen):
                return list(self.seen)
            time.sleep(0.02)
        raise AssertionError(f"no '{status}' post arrived; got {[p['status'] for p in self.seen]}")

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def listener():
    made = Listener()
    yield made
    made.close()


TOKENIZER_FILES = {
    "zimage": ("CANE_ZIMAGE_TOKENIZER", "data/models/stable_diffusion/Tongyi-MAI--Z-Image-Turbo/tokenizer"),
    "moss": ("CANE_MOSS_TOKENIZER", "plugins/comfyui/ComfyUI/comfy/text_encoders/qwen35_tokenizer"),
    "umt5": ("CANE_UMT5_FILE", "plugins/comfyui/ComfyUI/models/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
}


def need_tokenizer(name):
    """Skip the calling test when the model that owns this tokenizer is not installed."""
    from cane.shots import tokens
    env_key, rel = TOKENIZER_FILES[name]
    try:
        there = tokens._path(env_key, rel).exists()
    except RuntimeError:  # neither the tokenizer's own variable nor GUAARDVARK_ROOT is set
        there = False
    if not there:
        pytest.skip(f"the {name} tokenizer is not on this machine ({env_key}, or GUAARDVARK_ROOT)")
    for module in ("sentencepiece", "safetensors") if name == "umt5" else ("transformers",):
        pytest.importorskip(module)


needs_render_python = pytest.mark.skipif(
    not (RENDER_PYTHON and FFMPEG and FFPROBE),
    reason="no Python with the render dependencies (set CANE_TEST_PYTHON or create .venv), or no ffmpeg")
