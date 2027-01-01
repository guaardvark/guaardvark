"""The batch image route refuses a model name the catalog does not have.

It used to queue the batch on 'auto' while the reply named the model asked
for. generate_image over MCP queues through this route, so it reports the
refusal, and otherwise the model and warnings the route answered with. The
batch start, the catalog and the installed-model check are stand-ins: no GPU,
network or database, and the same answers whatever models are on the machine.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

import backend.api.batch_image_generation_api as api
from backend.services import offline_image_generator
from backend.services.job_types import RenderErrorKind, RenderFailure
from backend.tools import image_tools as it
from backend.utils.backend_http import BackendError

CATALOG = {"zimage-turbo": "repo/z", "flux-dev": "comfy:flux-dev", "sd-xl": "repo/sdxl", "user-lora-1": "user:lora"}


@pytest.fixture
def route(monkeypatch):
    started, probes = [], []
    # refusal_before_start answers None (installed) until a test sets installed.refusal.
    installed = SimpleNamespace(refusal=None)
    installed.refusal_before_start = lambda prompts: probes.extend(prompts) or installed.refusal
    monkeypatch.setattr(offline_image_generator, "get_image_generator", lambda: SimpleNamespace(
        available_models=dict(CATALOG), hidden_models={"user-lora-1"}))
    monkeypatch.setattr(api, "get_batch_image_generator", lambda: installed, raising=False)
    monkeypatch.setattr(api, "service_available", True)
    monkeypatch.setattr(api, "settings_validator_available", False)
    monkeypatch.setattr(api, "start_batch_from_prompts",
                        lambda prompts, **params: started.append(params) or "ImageBatch_test_1", raising=False)
    monkeypatch.setattr(api, "_apply_character_casting", lambda data, params: None)
    app = Flask(__name__)
    app.register_blueprint(api.batch_image_bp)
    return SimpleNamespace(client=app.test_client(), started=started, installed=installed, probes=probes)


def _post(route, **body):
    return route.client.post("/api/batch-image/generate/prompts", json={"prompts": ["a brass key"], **body})


@pytest.mark.parametrize("name", ["flux", "zimage", "Z-Image-Turbo", "sd-2.1"])
def test_an_unknown_model_is_refused_with_the_known_names(route, name):
    resp = _post(route, model=name)
    assert resp.status_code == 400 and route.started == []
    message = str(resp.get_json()["error"])
    assert f"Unknown image model '{name}'" in message
    assert "Known: auto, flux-dev, sd-xl, zimage-turbo." in message     # the hidden LoRA entry is not offered


@pytest.mark.parametrize("sent,queued", [("flux-dev", "flux-dev"), (" zimage-turbo ", "zimage-turbo"),
                                         ("auto", "auto"), ("", "auto"), (None, "auto")])
def test_a_catalog_name_or_auto_is_queued_under_that_name(route, sent, queued):
    resp = _post(route, model=sent)
    assert resp.status_code == 201
    assert resp.get_json()["data"]["parameters"]["model"] == queued == route.started[-1]["model"]


def test_no_model_in_the_request_means_auto(route):
    assert _post(route).get_json()["data"]["parameters"]["model"] == "auto"


@pytest.mark.parametrize("sent,probed,message", [
    (None, "auto", "No image model is downloaded yet. Open Settings → Image Models and download one."),
    ("zimage-turbo", "zimage-turbo", "'zimage-turbo' is not downloaded yet (repo/z)."),
])
def test_a_model_that_is_not_installed_is_refused_before_anything_is_queued(route, sent, probed, message):
    route.installed.refusal = RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, message)
    resp = _post(route, model=sent)
    assert resp.status_code == 409 and route.started == []
    assert route.probes[-1].model == probed
    body = resp.get_json()
    assert body["error"]["code"] == "MODEL_NOT_INSTALLED" and message in str(body["error"])
    failure = body["error"]["context"]["failure"]
    assert failure["kind"] == "model_not_installed" and failure["message"] == message


def _comfyui_missing(route, monkeypatch, offline_model):
    """The batch generator says where the prompt renders; ComfyUI is not installed."""
    from backend.services import comfyui_update_service as cus
    route.installed.image_generator = object()
    route.installed._prompt_offline_model = lambda prompt: offline_model
    monkeypatch.setattr(cus, "not_installed", lambda **kw: {
        "code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
        "installable": True, "installing": False})
    return cus


def test_a_comfyui_render_is_refused_before_anything_is_queued_when_comfyui_is_not_installed(route, monkeypatch):
    cus = _comfyui_missing(route, monkeypatch, None)
    resp = _post(route, model="flux-dev")
    assert resp.status_code == 409 and route.started == []
    body = resp.get_json()
    assert body["error"]["code"] == cus.NOT_INSTALLED_CODE
    assert body["error"]["message"] == cus.NOT_INSTALLED_MESSAGE
    failure = body["error"]["details"]["failure"]
    assert failure["kind"] == "comfyui_down" and failure["label"] == "ComfyUI not installed"
    assert failure["retryable"] is False and failure["installable"] is True


def test_a_model_that_renders_in_the_backend_is_queued_without_comfyui(route, monkeypatch):
    _comfyui_missing(route, monkeypatch, "repo/z")
    assert _post(route, model="zimage-turbo").status_code == 201
    assert route.started[-1]["model"] == "zimage-turbo"


def test_a_request_that_may_download_its_model_is_not_asked(route):
    route.installed.refusal = "not installed"
    assert _post(route, model="zimage-turbo", allow_model_download=True).status_code == 201
    assert route.probes == []


def test_a_model_download_does_not_stand_in_for_a_missing_comfyui(route, monkeypatch):
    """allow_model_download skips the model's install check, not ComfyUI's: the download brings no ComfyUI."""
    cus = _comfyui_missing(route, monkeypatch, None)
    route.installed.refusal = "not installed"
    resp = _post(route, model="flux-dev", allow_model_download=True)
    assert resp.status_code == 409 and route.started == [] and route.probes == []
    assert resp.get_json()["error"]["code"] == cus.NOT_INSTALLED_CODE


def _post_csv(route, monkeypatch, rows):
    """POST /generate/csv with the file's rows read as these BatchPrompts."""
    import io
    from backend.services.batch_image_generator import BatchPrompt
    route.installed.csv_prompts = lambda content, **params: [
        BatchPrompt(id=f"csv_{n}", prompt=text, model=model) for n, (text, model) in enumerate(rows)]
    started = []
    monkeypatch.setattr(api, "start_batch_from_csv", lambda content, **params: started.append(params) or "ImageBatch_csv_1")
    resp = route.client.post("/api/batch-image/generate/csv", content_type="multipart/form-data",
                             data={"file": (io.BytesIO(b"prompt\na brass key\n"), "rows.csv")})
    return resp, started


def test_a_csv_batch_is_refused_before_anything_is_queued_when_its_model_is_not_installed(route, monkeypatch):
    message = "'zimage-turbo' is not downloaded yet (repo/z)."
    route.installed.refusal = RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, message)
    resp, started = _post_csv(route, monkeypatch, [("a brass key", "zimage-turbo")])
    assert resp.status_code == 409 and started == []
    assert resp.get_json()["error"]["code"] == "MODEL_NOT_INSTALLED"
    assert [p.model for p in route.probes] == ["zimage-turbo"]


def test_a_csv_batch_with_one_comfyui_row_is_refused_when_comfyui_is_not_installed(route, monkeypatch):
    cus = _comfyui_missing(route, monkeypatch, None)
    route.installed._prompt_offline_model = lambda prompt: None if prompt.model == "flux-dev" else "repo/z"
    resp, started = _post_csv(route, monkeypatch, [("a brass key", "zimage-turbo"), ("a brass lock", "flux-dev")])
    assert resp.status_code == 409 and started == []
    body = resp.get_json()
    assert body["error"]["code"] == cus.NOT_INSTALLED_CODE
    assert body["error"]["details"]["failure"]["installable"] is True


def test_a_csv_batch_that_renders_in_the_backend_is_queued_without_comfyui(route, monkeypatch):
    _comfyui_missing(route, monkeypatch, "repo/z")
    resp, started = _post_csv(route, monkeypatch, [("a brass key", "zimage-turbo")])
    assert resp.status_code == 201 and len(started) == 1


def test_a_name_is_left_to_the_generator_when_the_catalog_cannot_be_read(monkeypatch):
    def broken():
        raise RuntimeError("diffusers missing")

    monkeypatch.setattr(offline_image_generator, "get_image_generator", broken)
    assert api.unknown_image_model_message("flux") is None


def test_generate_image_over_mcp_reports_the_refusal_and_what_the_route_queued(route, monkeypatch):
    def via_route(method, path, payload=None, timeout=None):
        resp = route.client.open(path, method=method, json=payload)
        body = resp.get_json()
        if resp.status_code >= 400:
            error = body.get("error")
            raise BackendError("http", error.get("message") if isinstance(error, dict) else str(error),
                               status=resp.status_code, body=body)
        return body["data"]

    monkeypatch.setattr(it, "_http_json", via_route)
    monkeypatch.setattr(it, "_resolve_cast_from_prompt", lambda prompt: [])
    tool = it.ImageGeneratorTool()
    tool.set_context({"transport": "mcp"})

    refused = tool.execute(prompt="a brass key", model="flux", wait_for_result=False)
    assert not refused.success and "Unknown image model 'flux'" in refused.error and "flux-dev" in refused.error

    queued = tool.execute(prompt="a brass key", model="flux-dev", wait_for_result=False)
    assert queued.success and "Model: flux-dev" in queued.output and queued.metadata["model"] == "flux-dev"

    # The route's answer wins over the name that was sent, and its warnings are shown.
    monkeypatch.setattr(it, "_http_json", lambda method, path, payload=None, timeout=None: {
        "batch_id": "ImageBatch_test_2", "parameters": {"model": "sd-xl", "steps": 25},
        "validation": {"warnings": ["guidance corrected to 7.5"]}})
    answered = tool.execute(prompt="a brass key", model="auto", wait_for_result=False)
    assert "Model: sd-xl" in answered.output and "Note: guidance corrected to 7.5" in answered.output
    assert answered.metadata["warnings"] == ["guidance corrected to 7.5"]
