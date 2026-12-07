"""The RAM wait names the idle plugin services holding RAM (issue #491).

When the system load gate makes a job wait for RAM, the wait message lists
the services that are running with nothing to do, with the RAM they hold,
and the batch's progress data carries them for the footer's Stop. A service
that is working, not running, external, or that does not answer is not
listed. No network, GPU or database: the plugin manager and the probes are
stand-ins.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.plugins import plugin_manager as pm
from backend.plugins.plugin_base import PluginStatus
from backend.services import idle_services as idle
from backend.services.job_operation_gate import (
    SystemLoadBusyError,
    SystemRamCapacityError,
    gpu_wait_message,
    ram_wait_idle_services,
)

RAM_SHORT = ("system RAM too low (not VRAM): 17.3 GB available (reserved 0.0 GB), "
             "need 16.0 GB + 1.5 GB floor. Swap does not count; pick a lighter model or add system RAM")


class _Manager:
    def __init__(self, status):
        self.status = status
        self.registry = SimpleNamespace(get_plugin=lambda pid: SimpleNamespace(
            id=pid, name={"audio_foundry": "Audio Foundry", "upscaling": "Upscaling"}[pid],
            port={"audio_foundry": 8206, "upscaling": 8202}[pid],
            config=SimpleNamespace(service_url=None)))

    def get_status(self, pid):
        return self.status.get(pid, PluginStatus.STOPPED)


@pytest.fixture
def box(monkeypatch):
    """Both services running and idle; Audio Foundry 2,662 MB, Upscaling 900 MB."""
    state = SimpleNamespace(
        status={"audio_foundry": PluginStatus.RUNNING, "upscaling": PluginStatus.RUNNING},
        idle={"audio_foundry": True, "upscaling": True},
        rss={8206: 2662, 8202: 900},
        external=set(),
        probed=[],
    )

    def probe_for(pid):
        def probe(base):
            state.probed.append((pid, base))
            answer = state.idle[pid]
            if isinstance(answer, Exception):
                raise answer
            return answer
        return probe

    monkeypatch.setattr(pm, "get_plugin_manager", lambda: _Manager(state.status))
    monkeypatch.setattr(pm, "service_url_override", lambda pid: None)
    monkeypatch.setattr(pm, "plugin_is_external", lambda pid: pid in state.external)
    monkeypatch.setattr(idle, "IDLE_PROBES", {pid: probe_for(pid) for pid in ("audio_foundry", "upscaling")})
    monkeypatch.setattr(idle, "_rss_mb", lambda port: state.rss.get(port))
    monkeypatch.setattr(idle, "_cache", None)
    return state


def test_idle_services_are_listed_with_their_ram_largest_first(box):
    assert idle.idle_services() == [
        {"id": "audio_foundry", "name": "Audio Foundry", "rss_mb": 2662},
        {"id": "upscaling", "name": "Upscaling", "rss_mb": 900},
    ]
    assert ("audio_foundry", "http://localhost:8206") in box.probed


@pytest.mark.parametrize("change", [
    lambda s: s.idle.update(audio_foundry=False),                     # a job is running
    lambda s: s.idle.update(audio_foundry=ConnectionError("down")),   # does not answer
    lambda s: s.status.update(audio_foundry=PluginStatus.STOPPED),    # not running
    lambda s: s.external.add("audio_foundry"),                        # someone else's
])
def test_a_service_that_is_not_idle_and_ours_is_not_listed(box, change):
    change(box)
    assert [s["id"] for s in idle.idle_services()] == ["upscaling"]


def test_a_service_holding_little_ram_is_not_named(box):
    box.rss[8202] = 23
    assert [s["id"] for s in idle.idle_services()] == ["audio_foundry"]


def test_the_answer_is_reused_for_a_few_seconds(box):
    idle.idle_services()
    box.idle["audio_foundry"] = False
    assert len(idle.idle_services()) == 2
    assert [s["id"] for s in idle.idle_services(max_age_s=0)] == ["upscaling"]


def test_the_ram_wait_names_the_idle_services(box):
    msg = gpu_wait_message(SystemLoadBusyError(RAM_SHORT), None, 1024)
    assert msg.startswith(f"Waiting for the system: {RAM_SHORT}. ")
    assert "Idle services holding RAM: Audio Foundry (2.6 GB), Upscaling (0.9 GB)." in msg
    assert "it starts again when next used" in msg
    assert [s["id"] for s in ram_wait_idle_services(SystemLoadBusyError(RAM_SHORT))] == ["audio_foundry", "upscaling"]


def test_a_service_whose_ram_is_unknown_is_named_without_a_size(box):
    box.rss.clear()
    assert "Idle services holding RAM: Audio Foundry, Upscaling." in gpu_wait_message(
        SystemLoadBusyError(RAM_SHORT), None, 1024)


@pytest.mark.parametrize("refusal", [
    SystemLoadBusyError("swap in use: 9.0 GB > 8 GB"),
    SystemLoadBusyError("loadavg high: 40.0 > 32"),
    SystemRamCapacityError("this job needs 40.0 GB of system RAM"),   # no wait can admit it
    RuntimeError("GPU is held by video_render:ImageBatch_1 — wait for completion"),
    None,
])
def test_other_waits_name_no_service(box, refusal):
    assert ram_wait_idle_services(refusal) == []
    assert "Idle services" not in gpu_wait_message(refusal, 2048, 4096)
    assert box.probed == []


def test_with_no_idle_service_the_message_is_as_before(box):
    box.idle.update(audio_foundry=False, upscaling=False)
    assert gpu_wait_message(SystemLoadBusyError(RAM_SHORT), None, 1024) == f"Waiting for the system: {RAM_SHORT}"


@pytest.mark.parametrize("jobs, expected", [
    ({"jobs": [], "inline_active": False}, True),
    ({"jobs": [{"status": "completed"}, {"status": "failed"}]}, True),
    ({"jobs": [{"status": "queued"}]}, False),
    ({"jobs": [{"status": "running"}]}, False),
    ({"jobs": [], "inline_active": True}, False),
])
def test_audio_foundry_is_idle_without_a_queued_running_or_inline_job(monkeypatch, jobs, expected):
    monkeypatch.setattr(idle, "_get_json", lambda url, headers=None: jobs if url.endswith("/jobs") else pytest.fail(url))
    assert idle._audio_foundry_idle("http://x") is expected


@pytest.mark.parametrize("status, expected", [
    ({"busy": False, "queued": 0, "model_loaded": "RealESRGAN_x4plus"}, True),
    ({"busy": True, "queued": 0}, False),
    ({"busy": False, "queued": 2}, False),
])
def test_the_upscaler_is_idle_when_not_busy_and_nothing_queued(monkeypatch, status, expected):
    from backend.utils import sidecar_guard
    seen = []
    monkeypatch.setattr(sidecar_guard, "read_internal_token", lambda pid: "tok" if pid == "upscaling" else None)

    def get(url, headers=None):
        seen.append(headers)
        return status if url.endswith("/status") else pytest.fail(url)

    monkeypatch.setattr(idle, "_get_json", get)
    assert idle._upscaling_idle("http://x") is expected
    assert seen == [{"Authorization": "Bearer tok"}]
