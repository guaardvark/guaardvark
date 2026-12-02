"""FLUX 3 Image Klein: its graph, its family and the FLUX.1 names it shares.

The graph is the official Comfy-Org distilled template
(image_flux3_klein_distilled_t2i) with the prompt upsampler on, as the model
card asks. Every FLUX 3 id and file name contains "flux", so FLUX.1's row and
the "flux" substring checks must not claim them; "klein" alone also names
FLUX.2 Klein, a different model.
"""
import json

import pytest

try:
    from backend.services import comfyui_image_generator as cig
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services import user_model_families as F
    from backend.services.image_render_limits import family_of, defaults_for
except Exception:  # pragma: no cover - import guard mirrors sibling tests
    pytest.skip("Backend modules not available", allow_module_level=True)


def _build(monkeypatch, **kw):
    monkeypatch.setattr(cig, "_flux3_upsampler_instructions", lambda *a, **k: "You are the prompt upsampler.")
    args = dict(prompt="a fox in the snow", negative="", lora_names=[], width=1024, height=1024,
                seed=7, steps=0, cfg=None, model="flux3-klein")
    args.update(kw)
    return ComfyUIImageGenerator(model="flux3-klein")._build_workflow(**args)


def test_graph_is_the_official_distilled_template_with_the_upsampler(monkeypatch):
    wf = _build(monkeypatch)
    assert wf["clip"]["inputs"] == {"clip_name": cig.FLUX3_CLIP, "type": "flux3"}
    assert wf["upsampler_clip"]["inputs"] == {"clip_name": cig.FLUX3_UPSAMPLER, "type": "flux3"}
    up = wf["upsample"]["inputs"]
    assert up["clip"] == ["upsampler_clip", 0] and up["prompt"] == "a fox in the snow"
    assert up["system_prompt"] == "You are the prompt upsampler." and up["max_length"] == 3584
    assert wf["positive"]["inputs"]["text"] == ["upsample", 0]
    s = wf["sampler"]["inputs"]
    assert (s["steps"], s["cfg"], s["sampler_name"], s["scheduler"]) == (15, 1.0, "er_sde", "simple")
    assert wf["latent"]["class_type"] == "EmptyFlux2LatentImage"
    # Distilled: a typed guidance is not used.
    assert _build(monkeypatch, cfg=5.0)["sampler"]["inputs"]["cfg"] == 1.0


def test_no_upsampler_instructions_refuses_instead_of_sampling_without(monkeypatch):
    monkeypatch.setattr(cig, "_flux3_upsampler_instructions", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="prompt upsampler"):
        ComfyUIImageGenerator(model="flux3-klein")._build_workflow(
            prompt="p", negative="", lora_names=[], width=1024, height=1024, seed=1, steps=15, cfg=1.0,
            model="flux3-klein")


def test_flux3_names_are_not_flux1():
    assert F.comfy_t2i_family("flux3-klein") == "flux3-klein"
    assert F.comfy_t2i_family("flux-dev") == "flux"
    assert family_of("flux3-klein") == "flux3-klein" and family_of("flux-dev") == "flux"
    files = [{"src": "diffusion_models/flux3-image-klein-int8-convrot.safetensors"},
             {"src": "vae/flux2-vae.safetensors"}]
    got = F.match_families(domain="image", files=files, src=None, hf_repo="black-forest-labs/flux-3-image-klein-comfy")
    assert [(m["family"], m["wired"]) for m in got] == [("flux3-klein", True)]
    d = defaults_for("flux3-klein", strict=False)
    assert (d["steps"], d["guidance"], d["prompt_style"]) == (15, 1.0, "natural")


def test_klein_files_it_cannot_sample_are_refused():
    assert "Blackwell" in F.weight_file_problem("flux3-klein", "flux3-image-klein-nvfp4.safetensors")
    assert "base" in F.weight_file_problem("flux3-klein", "flux3-image-klein-base-int8-convrot.safetensors")
    assert F.weight_file_problem("flux3-klein", "flux3-image-klein-int8-convrot.safetensors") is None


def test_a_comfyui_below_torch_27_is_refused_with_the_reason(monkeypatch):
    gen = ComfyUIImageGenerator(model="flux3-klein")
    monkeypatch.setattr(gen, "comfy_torch_version", lambda: (2, 6))
    with pytest.raises(RuntimeError, match="PyTorch 2.7 or newer"):
        gen.check_flux3_torch("flux3-klein")
    gen.check_flux3_torch("flux-dev")  # other models are not checked
    monkeypatch.setattr(gen, "comfy_torch_version", lambda: (2, 15))
    gen.check_flux3_torch("flux3-klein")
    monkeypatch.setattr(gen, "comfy_torch_version", lambda: None)
    gen.check_flux3_torch("flux3-klein")  # an unanswered probe does not refuse


# --- Where the upsampler instructions come from (#436) ---------------------
# The backend reads the template from the comfyui-workflow-templates package in
# its own environment first. With ComfyUI in another container that package is
# usually missing, so the template is then fetched from the generator's ComfyUI,
# which serves it at /templates/<name>.

_INSTRUCTIONS = "You are the prompt upsampler for FLUX 3."
_TEMPLATE = {"definitions": {"subgraphs": [{"nodes": [
    {"type": "PrimitiveStringMultiline", "widgets_values": ["a caption, not this one"]},
    {"type": "PrimitiveStringMultiline", "widgets_values": [_INSTRUCTIONS]},
]}]}}
_KLEIN_ARGS = dict(prompt="a fox in the snow", negative="", lora_names=[], width=1024, height=1024,
                   seed=7, steps=0, cfg=None, model="flux3-klein")


class _Resp:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise cig.requests.HTTPError(str(self.status_code))

    def json(self):
        return self._payload


@pytest.fixture
def asked(monkeypatch):
    """Empty instructions cache; the list of URLs fetched from ComfyUI."""
    cig._FLUX3_INSTRUCTIONS.clear()
    urls = []
    yield urls
    cig._FLUX3_INSTRUCTIONS.clear()


def _comfy_serves(monkeypatch, asked, status, payload=None):
    def get(url, timeout=None):
        asked.append(url)
        return _Resp(status, payload)
    monkeypatch.setattr(cig.requests, "get", get)


def _no_package(monkeypatch):
    def files(name):
        raise ModuleNotFoundError(name)
    monkeypatch.setattr("importlib.resources.files", files)


def _package(monkeypatch, tmp_path, template):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / cig.FLUX3_TEMPLATE).write_text(json.dumps(template), encoding="utf-8")
    monkeypatch.setattr("importlib.resources.files", lambda name: tmp_path)


def test_without_the_package_the_template_comes_from_the_generators_comfyui(monkeypatch, asked):
    _no_package(monkeypatch)
    _comfy_serves(monkeypatch, asked, 200, _TEMPLATE)
    wf = ComfyUIImageGenerator(comfy_url="http://other-host:8188/", model="flux3-klein")._build_workflow(**_KLEIN_ARGS)
    assert wf["upsample"]["inputs"]["system_prompt"] == _INSTRUCTIONS
    assert asked == ["http://other-host:8188/templates/image_flux3_klein_distilled_t2i.json"]


def test_the_package_is_read_first_and_comfyui_not_asked(monkeypatch, tmp_path, asked):
    _package(monkeypatch, tmp_path, _TEMPLATE)
    _comfy_serves(monkeypatch, asked, 200, {"definitions": {}})
    assert cig._flux3_upsampler_instructions("http://comfy:8188") == _INSTRUCTIONS
    assert asked == []


def test_found_at_comfyui_once_then_not_asked_again(monkeypatch, asked):
    _no_package(monkeypatch)
    _comfy_serves(monkeypatch, asked, 200, _TEMPLATE)
    for _ in range(3):
        assert cig._flux3_upsampler_instructions("http://comfy:8188") == _INSTRUCTIONS
    assert len(asked) == 1


def test_a_miss_is_not_kept_so_a_later_comfyui_is_found(monkeypatch, asked):
    _no_package(monkeypatch)
    _comfy_serves(monkeypatch, asked, 404)
    assert cig._flux3_upsampler_instructions("http://comfy:8188") is None
    _comfy_serves(monkeypatch, asked, 200, _TEMPLATE)
    assert cig._flux3_upsampler_instructions("http://comfy:8188") == _INSTRUCTIONS


def test_a_template_without_the_upsampler_node_is_not_taken(monkeypatch, asked):
    _no_package(monkeypatch)
    _comfy_serves(monkeypatch, asked, 200, {"definitions": {"subgraphs": [{"nodes": []}]}})
    assert cig._flux3_upsampler_instructions("http://comfy:8188") is None


def test_neither_source_says_what_is_missing_and_where_it_looked(monkeypatch, asked):
    _no_package(monkeypatch)
    _comfy_serves(monkeypatch, asked, 404)
    with pytest.raises(RuntimeError) as err:
        ComfyUIImageGenerator(comfy_url="http://other-host:8188", model="flux3-klein")._build_workflow(**_KLEIN_ARGS)
    msg = str(err.value)
    assert "image_flux3_klein_distilled_t2i.json" in msg
    assert "comfyui-workflow-templates" in msg and "http://other-host:8188" in msg
    assert "Update the ComfyUI plugin" not in msg
