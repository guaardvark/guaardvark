"""cane.shots.tokens: prompts counted with each target model's own tokenizer, read from the
Guaardvark checkout. A tokenizer whose files are not on this machine skips."""
import pytest

from cane.shots import tokens

FILES = {
    "zimage": ("CANE_ZIMAGE_TOKENIZER", "data/models/stable_diffusion/Tongyi-MAI--Z-Image-Turbo/tokenizer"),
    "moss": ("CANE_MOSS_TOKENIZER", "plugins/comfyui/ComfyUI/comfy/text_encoders/qwen35_tokenizer"),
    "umt5": ("CANE_UMT5_FILE", "plugins/comfyui/ComfyUI/models/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
}
SHORT = "a red car"
LONG = "a red car on a long desert road at dusk, seen from a low angle at the roadside"


def on_this_machine(name):
    env_key, rel = FILES[name]
    try:
        return tokens._path(env_key, rel).exists()
    except RuntimeError:  # neither the tokenizer's own variable nor GUAARDVARK_ROOT is set
        return False


@pytest.fixture(params=sorted(FILES))
def name(request):
    if not on_this_machine(request.param):
        pytest.skip(f"the {request.param} tokenizer is not on this machine ({FILES[request.param][0]}, or GUAARDVARK_ROOT)")
    if request.param == "umt5":
        pytest.importorskip("sentencepiece")
        pytest.importorskip("safetensors")
    else:
        pytest.importorskip("transformers")
    return request.param


def test_the_checkout_comes_from_the_environment_and_nowhere_else(monkeypatch, tmp_path):
    monkeypatch.delenv("GUAARDVARK_ROOT", raising=False)
    with pytest.raises(RuntimeError, match="GUAARDVARK_ROOT"):
        tokens.guaardvark_root()
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path / "gv"))
    assert tokens.guaardvark_root() == tmp_path / "gv"


def test_a_tokenizer_path_in_the_environment_wins_over_the_checkout(monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path / "gv"))
    monkeypatch.delenv("CANE_UMT5_FILE", raising=False)
    assert tokens._path("CANE_UMT5_FILE", "models/umt5.safetensors") == tmp_path / "gv" / "models" / "umt5.safetensors"
    monkeypatch.setenv("CANE_UMT5_FILE", str(tmp_path / "mine.safetensors"))
    assert tokens._path("CANE_UMT5_FILE", "models/umt5.safetensors") == tmp_path / "mine.safetensors"


def test_an_unknown_tokenizer_names_the_ones_there_are():
    with pytest.raises(KeyError, match="moss, umt5, zimage"):
        tokens.counter("clip")


def test_every_model_profile_names_a_tokenizer_this_module_has():
    from cane.shots import book
    assert {m["tokenizer"] for m in book.load_models().values()} <= set(tokens._LOADERS)


def test_a_longer_prompt_counts_more_tokens(name):
    assert tokens.count(name, LONG) > tokens.count(name, SHORT) > tokens.count(name, "")


def test_counting_is_repeatable_and_the_tokenizer_loads_once(name):
    assert tokens.counter(name) is tokens.counter(name)
    assert tokens.count(name, LONG) == tokens.counter(name)(LONG)


def test_the_wrapper_each_pipeline_adds_is_counted(name):
    """Z-Image and MOSS wrap the prompt in a chat template; Wan's UMT5 appends one end token."""
    empty = tokens.count(name, "")
    if name == "umt5":
        assert empty == 1
    else:
        assert empty >= 5


def test_moss_strips_the_prompt_as_its_comfyui_node_does():
    if not on_this_machine("moss"):
        pytest.skip("the moss tokenizer is not on this machine (CANE_MOSS_TOKENIZER, or GUAARDVARK_ROOT)")
    pytest.importorskip("transformers")
    assert tokens.count("moss", f"  {SHORT}\n") == tokens.count("moss", SHORT)
