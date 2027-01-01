"""A cancelled job stops, leaves no file, is never registered and reads as
cancelled, on every kind of engine: one that yields audio in pieces (Kokoro),
one that calls back per step (Stable Audio Open) and one that runs in a daemon
which answers only when it is finished (ACE-Step, Stable Audio 3)."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backends.audio_fx_sao import StableAudioOpenBackend  # noqa: E402
from backends.base import GenerationCancelled, GenerationResult, stop_between_layers  # noqa: E402
from backends.music_gen_acestep import ACEStepBackend  # noqa: E402
from backends.voice_gen_kokoro import KokoroBackend  # noqa: E402
from service import app as app_module  # noqa: E402
from service.dispatcher import Dispatcher, Intent  # noqa: E402
from service.jobs import JobCancel, JobManager  # noqa: E402

DAEMON = '''
import json, pathlib, sys, time
for line in sys.stdin:
    command = json.loads(line)
    if command["op"] == "generate":
        pathlib.Path(command["params"]["out_path"]).write_bytes(b"half a song")
        time.sleep(60)
    print(json.dumps({"ok": True}), flush=True)
'''


def _wait_for(check, timeout_s: float = 10.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out")


def _ended(manager: JobManager, job_id: str) -> dict:
    return _wait_for(lambda: (lambda j: j if j["status"] in ("done", "error", "cancelled") else None)(manager.get(job_id)))


def test_kokoro_stops_between_the_pieces_of_one_text(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    cancel = threading.Event()
    spoken = []

    def pipeline(text, voice):
        for number in range(10):
            spoken.append(number)
            if number == 2:
                cancel.set()
            yield "", "", np.zeros(2400, dtype=np.float32)

    kokoro = KokoroBackend(output_root=tmp_path)
    kokoro._pipelines = {"a": pipeline}
    monkeypatch.setattr(kokoro, "_voice_path", lambda voice: "voice.pt")
    with pytest.raises(GenerationCancelled):
        kokoro.generate(text="A long text.", voice_id="af_heart", cancel_event=cancel)
    assert spoken == [0, 1, 2]
    assert list(tmp_path.iterdir()) == []


def test_a_cancel_ends_a_forward_pass_at_the_next_layer_of_its_own_thread():
    torch = pytest.importorskip("torch")
    cancel, seen = threading.Event(), []

    class Layer(torch.nn.Module):
        def forward(self, x):
            seen.append(x)
            if len(seen) == 2:
                cancel.set()
            return x + 1

    model = torch.nn.Sequential(*[Layer() for _ in range(5)])
    with pytest.raises(GenerationCancelled):
        with stop_between_layers(model, cancel, "while speaking a piece"):
            model(0)
    assert seen == [0, 1]
    # A reply streamed from another thread goes on, and nothing stays hooked.
    other = []
    with stop_between_layers(model, cancel, "while speaking a piece"):
        reply = threading.Thread(target=lambda: other.append(model(10)))
        reply.start()
        reply.join()
    assert other == [15] and model(0) == 5


def test_stable_audio_open_stops_at_a_step(tmp_path):
    pytest.importorskip("torch")
    cancel = threading.Event()
    steps = []

    def pipeline(prompt, *, callback, callback_steps, num_inference_steps, **_):
        for step in range(num_inference_steps):
            steps.append(step)
            if step == 3:
                cancel.set()
            callback(step, None, None)
        raise AssertionError("ran every step")

    sao = StableAudioOpenBackend(output_root=tmp_path)
    sao._pipeline, sao._device = pipeline, "cpu"
    with pytest.raises(GenerationCancelled):
        sao.generate(prompt="rain", cancel_event=cancel)
    assert steps == [0, 1, 2, 3]
    assert list(tmp_path.iterdir()) == []


def test_a_daemon_engine_is_ended_with_its_partial_file(tmp_path):
    script = tmp_path / "daemon.py"
    script.write_text(DAEMON)
    out = tmp_path / "out"
    engine = ACEStepBackend(output_root=out)
    engine._start_daemon(Path(sys.executable), script)
    cancel = threading.Event()
    threading.Thread(target=lambda: (_wait_for(lambda: list(out.glob("*.wav"))), cancel.set()), daemon=True).start()
    started = time.monotonic()
    with pytest.raises(GenerationCancelled):
        engine.generate(style_prompt="waltz", duration_s=10, cancel_event=cancel)
    assert time.monotonic() - started < 10
    assert not engine.is_loaded
    assert list(out.iterdir()) == []


def test_a_cancel_while_the_model_loads_ends_the_load_and_the_next_job_loads_again(tmp_path):
    script = tmp_path / "slow.py"
    script.write_text(DAEMON.replace('command["op"] == "generate"', 'command["op"] == "load"').replace(
        'pathlib.Path(command["params"]["out_path"]).write_bytes(b"half a song")',
        f'pathlib.Path({str(tmp_path / "loading")!r}).touch()'))
    quick = tmp_path / "quick.py"
    quick.write_text(DAEMON.replace("time.sleep(60)", "pass").replace(
        '{"ok": True}', '{"ok": True, "duration_s": 10, "sample_rate": 44100, "generation_seconds": 1}'))

    class Engine(ACEStepBackend):
        script_path = script

        def availability(self):
            return True, None

        def load(self):
            self._start_daemon(Path(sys.executable), self.script_path)
            self._send({"op": "load"}, timeout_s=60)

    engine = Engine(output_root=tmp_path / "out")
    dispatcher = Dispatcher()
    dispatcher.register(Intent.MUSIC, engine)
    cancel = threading.Event()
    threading.Thread(target=lambda: (_wait_for((tmp_path / "loading").exists), cancel.set()), daemon=True).start()
    started = time.monotonic()
    with pytest.raises(GenerationCancelled):
        dispatcher.generate(Intent.MUSIC, style_prompt="waltz", duration_s=10, cancel_event=cancel)
    assert time.monotonic() - started < 10
    assert not engine.is_loaded

    Engine.script_path = quick
    dispatcher.generate(Intent.MUSIC, style_prompt="waltz", duration_s=10, cancel_event=threading.Event())
    assert engine.is_loaded
    engine._kill_proc()


def _manager(tmp_path, monkeypatch, generate) -> tuple[JobManager, list]:
    """The service's own job runner over a stand-in dispatcher."""
    registered = []
    monkeypatch.setattr(app_module, "_dispatcher", SimpleNamespace(generate=generate))
    monkeypatch.setattr(app_module, "register_output", lambda result, **_: registered.append(result.path) or {"id": 7})
    return JobManager(runner=app_module._job_runner, jobs_dir=tmp_path / "jobs"), registered


def test_a_cancel_while_the_file_is_written_removes_the_file(tmp_path, monkeypatch):
    clip = tmp_path / "clip.wav"
    writing, go_on = threading.Event(), threading.Event()

    def generate(intent, **_):
        writing.set()
        go_on.wait(10)
        clip.write_bytes(b"RIFF")
        return GenerationResult(path=clip, duration_s=1.0, sample_rate=24000, meta={})

    manager, registered = _manager(tmp_path, monkeypatch, generate)
    job_id = manager.submit("voice", {"text": "hello"})
    assert writing.wait(10)
    assert manager.cancel(job_id) is True
    go_on.set()
    job = _ended(manager, job_id)
    assert job["status"] == "cancelled" and job["error_kind"] == "cancelled" and job["result"] is None
    assert not clip.exists() and registered == []


def test_a_cancel_is_refused_once_the_result_is_being_filed(tmp_path, monkeypatch):
    clip = tmp_path / "clip.wav"
    clip.write_bytes(b"RIFF")
    result = GenerationResult(path=clip, duration_s=1.0, sample_rate=24000, meta={})
    manager, registered = _manager(tmp_path, monkeypatch, lambda intent, **_: result)
    answers = []
    monkeypatch.setattr(app_module, "register_output", lambda result, **_: (
        answers.append(manager.cancel(manager.list()[0]["id"])), registered.append(result.path), {"id": 7})[-1])
    job = _ended(manager, manager.submit("voice", {"text": "hello"}))
    assert answers == [False]
    assert job["status"] == "done" and job["result"]["document_id"] == 7 and clip.exists()


def test_a_request_and_the_filing_never_both_win():
    asked_first, filed_first = JobCancel(), JobCancel()
    assert asked_first.request() is True and asked_first.close() is False
    assert filed_first.close() is True and filed_first.request() is False and not filed_first.is_set()
