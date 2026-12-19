"""Manage Chat Models: name normalising, fit, listing, pull and delete against a fake Ollama."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.services import ollama_model_catalog as omc

GB = 1024 ** 3


# --- a fake Ollama over real HTTP -------------------------------------------

class FakeOllama:
    def __init__(self):
        self.tags = []
        self.version = "0.40.17"
        self.pull_lines = []
        self.pull_status_code = 200
        self.pulled = []
        self.deleted = []
        self.delete_status = 200
        self.release = threading.Event()
        self.release.set()

    def handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # quiet
                pass

            def _json(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(length) or b"{}")

            def do_GET(self):
                if self.path == "/api/tags":
                    self._json(200, {"models": fake.tags})
                elif self.path == "/api/version":
                    self._json(200, {"version": fake.version})
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self):
                if self.path != "/api/pull":
                    self._json(404, {"error": "not found"})
                    return
                fake.pulled.append(self._body())
                if fake.pull_status_code != 200:
                    self._json(fake.pull_status_code, {"error": "pull model manifest: file does not exist"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for i, line in enumerate(fake.pull_lines):
                    if i == 1:
                        fake.release.wait(5)
                    self.wfile.write((json.dumps(line) + "\n").encode())
                    self.wfile.flush()

            def do_DELETE(self):
                body = self._body()
                fake.deleted.append(body)
                if fake.delete_status != 200:
                    self._json(fake.delete_status, {"error": "model not found"})
                    return
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        return Handler


@pytest.fixture(autouse=True)
def _no_saved_update_check(monkeypatch, tmp_path):
    """The listing reads a saved Check for updates; these tests have none."""
    from backend.services import ollama_update_check
    monkeypatch.setattr(ollama_update_check, "saved_path", lambda: tmp_path / "ollama_update_check.json")


@pytest.fixture
def fake_ollama(monkeypatch):
    fake = FakeOllama()
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(omc, "ollama_base_url", lambda: f"http://127.0.0.1:{server.server_address[1]}")
    forgotten = []
    monkeypatch.setattr(omc, "_forget_cached", forgotten.append)
    fake.forgotten = forgotten
    omc.reset_pull_state()
    yield fake
    fake.release.set()
    server.shutdown()
    server.server_close()
    omc.reset_pull_state()


def _tag(name, digest="a" * 64, size=3 * GB, family="qwen35", params="4.2B"):
    return {"name": name, "model": name, "digest": digest, "size": size,
            "details": {"family": family, "parameter_size": params, "quantization_level": "Q4_K_M"}}


def _wait_done(timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        st = omc.pull_status()
        if not st["is_downloading"]:
            return st
        time.sleep(0.02)
    raise AssertionError(f"pull still running: {omc.pull_status()}")


# --- normalising -------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("qwen3:8b", "qwen3:8b"),
    ("  Qwen3.5  ", "qwen3.5:latest"),
    ("nomic-embed-text", "nomic-embed-text:latest"),
    ("library/gemma4:12b", "gemma4:12b"),
    ("satgeze/gemma4-12b-uncensored-1.5m", "satgeze/gemma4-12b-uncensored-1.5m:latest"),
    ("ollama run qwen3.5:4b", "qwen3.5:4b"),
    ("ollama pull gemma4:e4b", "gemma4:e4b"),
    ("hf.co/unsloth/Qwen3-8B-GGUF:Q4_K_M", "hf.co/unsloth/Qwen3-8B-GGUF:Q4_K_M"),
    ("hf.co/unsloth/Qwen3-8B-GGUF", "hf.co/unsloth/Qwen3-8B-GGUF"),
    ("huggingface.co/bartowski/Some-Model-GGUF:IQ4_XS", "hf.co/bartowski/Some-Model-GGUF:IQ4_XS"),
    ("https://ollama.com/library/qwen3.5:9b", "qwen3.5:9b"),
    ("https://ollama.com/library/qwen3.5", "qwen3.5:latest"),
    ("https://ollama.com/library/qwen3.5/tags", "qwen3.5:latest"),
    ("ollama.com/library/gemma4:12b", "gemma4:12b"),
    ("https://www.ollama.com/someone/their-model:v2", "someone/their-model:v2"),
    ("https://huggingface.co/unsloth/Qwen3-8B-GGUF", "hf.co/unsloth/Qwen3-8B-GGUF"),
    ("https://huggingface.co/unsloth/Qwen3-8B-GGUF/tree/main", "hf.co/unsloth/Qwen3-8B-GGUF"),
    ("https://huggingface.co/unsloth/Qwen3-8B-GGUF/blob/main/Qwen3-8B-Q5_K_M.gguf",
     "hf.co/unsloth/Qwen3-8B-GGUF:Q5_K_M"),
    ("https://huggingface.co/unsloth/Qwen3-8B-GGUF?show_file_info=x", "hf.co/unsloth/Qwen3-8B-GGUF"),
    ("https://hf.co/unsloth/Qwen3-8B-GGUF", "hf.co/unsloth/Qwen3-8B-GGUF"),
])
def test_normalize_accepts(text, expected):
    assert omc.normalize_model_ref(text) == expected


@pytest.mark.parametrize("text", [
    "",
    "   ",
    "https://evil.example.com/library/qwen3",
    "http://127.0.0.1:11434/api/pull",
    "https://ollama.com.evil.example/library/qwen3",
    "https://user:pw@ollama.com/library/qwen3",
    "https://ollama.com:8443/library/qwen3",
    "file:///etc/passwd",
    "ftp://ollama.com/library/qwen3",
    "https://ollama.com/library",
    "https://ollama.com/library/qwen3/blobs/abc",
    "https://huggingface.co/datasets/user/repo",
    "https://huggingface.co/user",
    "https://huggingface.co/user/repo/discussions/1",
    "https://huggingface.co/user/repo/blob/main/model.gguf",
    "qwen3:8b; rm -rf /",
    "qwen3:8b\nqwen3:4b",
    "../../etc:passwd",
    "a/b/c:d",
    "registry.ollama.ai/library/qwen3:8b",
    "example.com/model:tag",
    "-model:tag",
    "model:-tag",
    "hf.co/user",
    "q" * 400,
])
def test_normalize_rejects(text):
    with pytest.raises(omc.ModelRefError):
        omc.normalize_model_ref(text)


# --- catalog ----------------------------------------------------------------

def test_tracked_catalog_is_well_formed():
    catalog = omc.load_catalog()
    models = catalog["models"]
    assert catalog["refreshed_at"]
    assert 15 <= len(models) <= 30
    names = [m["name"] for m in models]
    assert len(names) == len(set(names))
    groups = {m["group"] for m in models}
    assert {"chat", "vision", "coding", "embedding"} <= groups
    for m in models:
        assert omc.normalize_model_ref(m["name"]) == m["name"], m["name"]
        assert m["digest"].startswith("sha256:") and len(m["digest"]) == 71
        assert m["size_bytes"] > 0 and m["params_b"] and m["good_at"]
    # Small picks for weak machines and large ones for 24 GB cards.
    assert any(m["size_bytes"] < 3e9 and m["group"] == "chat" for m in models)
    assert any(m["size_bytes"] > 15e9 for m in models)
    # The models start.sh installs by default are in the catalog.
    from backend.services import hardware_policy as hp
    for default in (hp.STANDARD_CHAT_MODEL, hp.SMALL_CHAT_MODEL, hp.TINY_CHAT_MODEL):
        assert default in names
    assert "nomic-embed-text:latest" in names


# --- fit ---------------------------------------------------------------------

MACHINE_16G_CARD = {"total_ram_gb": 62.0, "ram_floor_gb": 6.0, "total_vram_mb": 16376, "gpu_reserve_mb": 2048, "wsl": False}
MACHINE_CPU_8G = {"total_ram_gb": 7.7, "ram_floor_gb": 0.8, "total_vram_mb": 0, "gpu_reserve_mb": 0, "wsl": False}


def test_need_uses_the_measured_family_profile():
    # gemma4:12b: 8.02 GB download plus the gemma4 profile at 4096 tokens.
    need = omc.memory_need_mb(8_021_618_941, 11.9, "gemma4")
    assert 9000 < need < 9300
    # An unmeasured family takes the high fallback (0.08 MB/B/token).
    unknown = omc.memory_need_mb(8_021_618_941, 11.9, "somefamily")
    assert unknown > need + 2000


def test_fit_on_a_card():
    assert omc.fit_for(9200, MACHINE_16G_CARD)["fit"] == "gpu"
    split = omc.fit_for(20000, MACHINE_16G_CARD)
    assert split["fit"] == "split" and split["fits_vram"] is False and split["fits_ram"] is True
    assert omc.fit_for(200000, MACHINE_16G_CARD)["fit"] == "too_big"


def test_fit_without_a_card():
    cpu = omc.fit_for(3500, MACHINE_CPU_8G)
    assert cpu["fit"] == "cpu" and cpu["fits_vram"] is None
    assert omc.fit_for(9200, MACHINE_CPU_8G)["fit"] == "too_big"


def test_needs_newer_ollama():
    assert omc.needs_newer_ollama("0.41.0", "0.40.17") is True
    assert omc.needs_newer_ollama("0.30.0", "0.40.17") is False
    assert omc.needs_newer_ollama(None, "0.40.17") is False
    assert omc.needs_newer_ollama("0.41.0", None) is False


# --- listing -----------------------------------------------------------------

def test_listing_marks_installed_updates_and_in_use(fake_ollama, monkeypatch):
    monkeypatch.setattr(omc, "machine_info", lambda: dict(MACHINE_16G_CARD))
    catalog = omc.load_catalog()
    by_name = {m["name"]: m for m in catalog["models"]}
    current = by_name["qwen3.5:4b"]["digest"].replace("sha256:", "")
    fake_ollama.tags = [
        _tag("qwen3.5:4b", digest=current),
        _tag("gemma4:12b", digest="0" * 64, family="gemma4", params="11.9B"),
        _tag("nomic-embed-text:latest", digest=by_name["nomic-embed-text:latest"]["digest"][7:], family="nomic-bert"),
        _tag("someone/custom:latest", digest="1" * 64, size=2 * GB),
    ]
    data = omc.build_listing(in_use={"qwen3.5:4b": "chat", "nomic-embed-text": "embedding"})
    rows = {r["name"]: r for r in data["models"]}
    assert data["ollama"] == {"online": True, "version": "0.40.17"}
    assert rows["qwen3.5:4b"]["installed"] and not rows["qwen3.5:4b"]["update_available"]
    assert rows["qwen3.5:4b"]["in_use"] == "chat"
    assert rows["gemma4:12b"]["installed"] and rows["gemma4:12b"]["update_available"]
    assert rows["gemma4:12b"]["in_use"] is None
    assert rows["nomic-embed-text:latest"]["in_use"] == "embedding"
    assert rows["qwen3.5:9b"]["installed"] is False
    assert rows["gemma4:12b"]["fit"] == "gpu"
    assert all(r["fit"] in ("gpu", "split", "too_big") for r in rows.values())
    others = data["installed_other"]
    assert [o["name"] for o in others] == ["someone/custom:latest"]
    assert data["catalog_refreshed_at"] == catalog["refreshed_at"]


def test_update_is_offered_only_for_a_build_older_than_the_catalog():
    old = {"name": "m:1", "digest": "a" * 64, "modified_at": "2026-10-01T10:00:00.1-05:00"}
    fresh = {**old, "modified_at": "2026-11-30T10:00:00.1-05:00"}
    assert omc.update_available("m:1", "b" * 12, "2026-11-29", [old]) is True
    # Pulled on or after the refresh: the build served then, or a later one.
    assert omc.update_available("m:1", "b" * 12, "2026-11-29", [fresh]) is False
    assert omc.update_available("m:1", "a" * 12, "2026-11-29", [old]) is False
    no_date = {k: v for k, v in old.items() if k != "modified_at"}
    assert omc.update_available("m:1", "b" * 12, "2026-11-29", [no_date]) is True


def test_listing_names_a_twice_listed_model_once(fake_ollama, monkeypatch):
    monkeypatch.setattr(omc, "machine_info", lambda: dict(MACHINE_16G_CARD))
    fake_ollama.tags = [_tag("someone/custom:latest", digest="1" * 64),
                        _tag("someone/custom:latest", digest="2" * 64)]
    others = omc.build_listing(in_use={})["installed_other"]
    assert [o["name"] for o in others] == ["someone/custom:latest"]


def test_listing_when_ollama_is_offline(monkeypatch):
    monkeypatch.setattr(omc, "ollama_base_url", lambda: "http://127.0.0.1:9")
    monkeypatch.setattr(omc, "machine_info", lambda: dict(MACHINE_CPU_8G))
    data = omc.build_listing(in_use={})
    assert data["ollama"]["online"] is False
    assert data["installed_other"] == []
    assert data["models"] and not any(r["installed"] for r in data["models"])


# --- pull ----------------------------------------------------------------------

def test_pull_reports_progress_and_completes(fake_ollama):
    fake_ollama.release.clear()
    fake_ollama.pull_lines = [
        {"status": "pulling manifest"},
        {"status": "pulling aaa", "digest": "sha256:aaa", "total": 2 * GB, "completed": GB},
        {"status": "pulling aaa", "digest": "sha256:aaa", "total": 2 * GB, "completed": 2 * GB},
        {"status": "pulling bbb", "digest": "sha256:bbb", "total": 1000, "completed": 1000},
        {"status": "verifying sha256 digest"},
        {"status": "writing manifest"},
        {"status": "success"},
    ]
    st = omc.start_pull("qwen3.5:9b", 6.1)
    assert st["is_downloading"] and st["status"] == "starting" and st["total_gb"] == 6.1
    with pytest.raises(omc.PullBusyError):
        omc.start_pull("gemma4:12b")
    fake_ollama.release.set()
    st = _wait_done()
    assert st["status"] == "completed" and st["progress"] == 100 and st["error"] is None
    assert st["downloaded_gb"] == pytest.approx(2.0, abs=0.01)
    assert fake_ollama.pulled == [{"model": "qwen3.5:9b", "stream": True}]
    assert fake_ollama.forgotten == ["qwen3.5:9b"]


def test_pull_error_line_fails_with_its_reason(fake_ollama):
    fake_ollama.pull_lines = [
        {"status": "pulling manifest"},
        {"error": "max retries exceeded: no space left on device"},
    ]
    omc.start_pull("qwen3.5:9b")
    st = _wait_done()
    assert st["status"] == "failed" and "no space left" in st["error"]
    assert fake_ollama.forgotten == []


def test_pull_unknown_model_fails(fake_ollama):
    fake_ollama.pull_status_code = 500
    omc.start_pull("nosuch:model")
    st = _wait_done()
    assert st["status"] == "failed" and "No model by that name" in st["error"]


def test_pull_errors_say_which_manifest_failure_it_was():
    assert "No model by that name" in omc._friendly_error(
        RuntimeError("pull model manifest: file does not exist"))
    assert "needs a newer Ollama" in omc._friendly_error(RuntimeError(
        "pull model manifest: 412: The model you are attempting to pull requires a newer version of Ollama."))
    network = omc._friendly_error(RuntimeError("pull model manifest: dial tcp: lookup example.invalid: no such host"))
    assert "No model by that name" not in network and "no such host" in network


def test_pull_cut_short_is_a_failure(fake_ollama):
    fake_ollama.pull_lines = [
        {"status": "pulling manifest"},
        {"status": "pulling aaa", "digest": "sha256:aaa", "total": GB, "completed": 10},
    ]
    omc.start_pull("qwen3.5:9b")
    st = _wait_done()
    assert st["status"] == "failed" and "without finishing" in st["error"]


def test_pull_with_ollama_down(monkeypatch):
    omc.reset_pull_state()
    monkeypatch.setattr(omc, "ollama_base_url", lambda: "http://127.0.0.1:9")
    omc.start_pull("qwen3.5:9b")
    st = _wait_done()
    assert st["status"] == "failed" and "Plugins page" in st["error"]
    omc.reset_pull_state()


# --- delete ----------------------------------------------------------------------

def test_delete_installed_model(fake_ollama):
    fake_ollama.tags = [_tag("someone/custom:latest")]
    assert omc.delete_model("someone/custom:latest", in_use={}) == "someone/custom:latest"
    assert fake_ollama.deleted == [{"model": "someone/custom:latest"}]
    assert fake_ollama.forgotten == ["someone/custom:latest"]


def test_delete_takes_the_listed_name_as_it_is(fake_ollama):
    fake_ollama.tags = [_tag("huggingface.co/u/r:Q4"), _tag("someone/custom:latest")]
    assert omc.delete_model("huggingface.co/u/r:Q4", in_use={}) == "huggingface.co/u/r:Q4"
    with pytest.raises(omc.ModelNotInstalledError):
        omc.delete_model("someone/custom", in_use={})
    assert fake_ollama.deleted == [{"model": "huggingface.co/u/r:Q4"}]


def test_delete_is_refused_when_the_models_in_use_cannot_be_read(fake_ollama, monkeypatch):
    fake_ollama.tags = [_tag("qwen3.5:4b")]
    from backend import config

    def unreadable():
        raise OSError("settings unreadable")

    monkeypatch.setattr(config, "_read_saved_model_name", unreadable)
    with pytest.raises(omc.InUseUnknownError):
        omc.delete_model("qwen3.5:4b")
    assert fake_ollama.deleted == []


def test_the_model_chat_falls_back_to_counts_as_in_use(monkeypatch):
    from backend import config
    monkeypatch.setattr(config, "_read_saved_model_name", lambda: "gone:latest")
    monkeypatch.setattr(config, "get_default_llm", lambda: "qwen3.5:4b")
    monkeypatch.setattr(config, "get_active_embedding_model", lambda: None)
    assert omc._models_in_use() == {"gone:latest": "chat", "qwen3.5:4b": "chat"}


def test_delete_refuses_models_in_use(fake_ollama):
    fake_ollama.tags = [_tag("qwen3.5:4b"), _tag("nomic-embed-text:latest")]
    with pytest.raises(omc.ModelInUseError) as chat:
        omc.delete_model("qwen3.5:4b", in_use={"qwen3.5:4b": "chat"})
    assert chat.value.role == "chat"
    with pytest.raises(omc.ModelInUseError) as embed:
        omc.delete_model("nomic-embed-text:latest", in_use={"nomic-embed-text": "embedding"})
    assert embed.value.role == "embedding"
    assert fake_ollama.deleted == []


def test_delete_refuses_a_model_that_is_not_installed(fake_ollama):
    fake_ollama.tags = [_tag("qwen3.5:4b")]
    with pytest.raises(omc.ModelNotInstalledError):
        omc.delete_model("gemma4:12b", in_use={})
    assert fake_ollama.deleted == []
