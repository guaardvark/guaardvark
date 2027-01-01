"""Family-aware character LoRA strength (Z-Image / SDXL / FLUX)."""
from backend.services.cast_lock import (
    DEFAULT_FLUX_DEV_STRENGTH,
    DEFAULT_SDXL_STRENGTH,
    DEFAULT_ZIMAGE_STRENGTH,
    apply_lock,
    resolve_lora_strength,
    subjects_to_lock,
)


def test_resolve_lora_strength_zimage_default():
    assert resolve_lora_strength("zimage-turbo") == DEFAULT_ZIMAGE_STRENGTH
    assert resolve_lora_strength("zimage") == DEFAULT_ZIMAGE_STRENGTH


def test_resolve_lora_strength_sdxl_and_flux():
    assert resolve_lora_strength("sdxl") == DEFAULT_SDXL_STRENGTH
    assert resolve_lora_strength("flux-dev") == DEFAULT_FLUX_DEV_STRENGTH


def test_resolve_lora_strength_override_wins():
    assert resolve_lora_strength("zimage-turbo", 0.55) == 0.55
    assert resolve_lora_strength("sdxl", 1.2) == 1.2


def test_apply_lock_and_subjects_lora_includes_bible_when_requested():
    class S:
        def __init__(self):
            self.lora_path = "/tmp/x.safetensors"
            self.trigger_word = "tok"
            self.name = "Hero"
            self.bible = (
                "Hero: black armored plating with rivets on chest and shoulders, "
                "pointed cowl, white LED eyes, utility belt with pouches, black bat emblem"
            )
            self.training_settings_json = {
                "class_token": "man",
                "bible_identity_marks": "shaved head, sunglasses",
            }

    paths, lock = subjects_to_lock([S()], include_bible=True)
    assert paths == ["/tmp/x.safetensors"]
    assert "tok" in lock
    assert "a photo of tok" in lock
    assert "shaved head" in lock
    # Vision bible must reach Batch/Chat/Video so costume detail sticks
    assert "armored plating" in lock
    assert "white LED eyes" in lock
    assert "Hero:" not in lock  # name label stripped
    assert apply_lock("neon alley", lock).startswith("a photo of tok")


def test_subjects_to_lock_can_skip_bible():
    class S:
        def __init__(self):
            self.lora_path = "/tmp/x.safetensors"
            self.trigger_word = "tok"
            self.name = "Hero"
            self.bible = "armored plating with rivets"
            self.training_settings_json = {"class_token": "man", "bible_identity_marks": "cowl"}

    _, lock = subjects_to_lock([S()], include_bible=False)
    assert "cowl" in lock
    assert "armored plating" not in lock


def test_apply_lock_skips_double_prefix():
    lock = "a photo of tok, man, shaved"
    already = "a photo of tok, man, shaved, neon alley"
    assert apply_lock(already, lock) == already
    assert apply_lock("a photo of tok, different scene", lock) == "a photo of tok, different scene"


def test_full_body_shortens_the_lock_and_leaves_face_detail_out():
    from backend.services.character_generator_service import asks_full_body

    for text in ("full body photo of Hero", "Hero, full-length, in a bar", "head to toe, walking"):
        assert asks_full_body(text)
    for text in ("close-up of Hero", "a full bar behind Hero", "upper body, singing", ""):
        assert not asks_full_body(text)
    for text in ("in a full-length gown at a gala, close-up", "beside a full-length mirror",
                 "in a full-length red evening gown, face close up", "a hall of full-length mirrors"):
        assert not asks_full_body(text)
    assert asks_full_body("a full-length portrait in a red gown")

    class S:
        lora_path, trigger_word, name = "/tmp/x.safetensors", "tok", "Hero"
        bible = ("A woman with black hair, one small beauty mark on her cheek, on the right side of the picture. "
                 "A tattoo sleeve on her arm on the left side of the picture.")
        training_settings_json = {"class_token": "woman", "bible_identity_marks": "black hair"}

    _, lock = subjects_to_lock([S()], full_body=True)
    assert "beauty mark" not in lock and "right side of the picture" not in lock
    assert "tattoo sleeve on her arm on the left side of the picture" in lock
    assert lock.count("black hair") == 1  # the marks list does not say it twice
    out = apply_lock("full body photo of Hero", lock, full_body=True)
    assert out.startswith("a photo of tok, woman, full body shot, head to toe")
    assert out.index("full body photo of Hero") < out.index("black hair")
    assert apply_lock("a photo of tok, full body", lock, full_body=True) == "a photo of tok, full body"
    S.bible = "A woman with black hair, " + "a long green coat with brass buttons, " * 20
    assert len(subjects_to_lock([S()], full_body=True)[1]) < 320 < len(subjects_to_lock([S()])[1])
    S.bible = ""
    assert "black hair" in subjects_to_lock([S()], full_body=True)[1]  # no bible: the marks stay


def _member(name, bible):
    from types import SimpleNamespace
    return SimpleNamespace(lora_path=f"/tmp/{name}.safetensors", trigger_word=f"{name}tok", name=name, bible=bible,
                           training_settings_json={"class_token": "woman", "bible_identity_marks": "red hair"})


def test_a_bible_is_cut_at_the_end_of_a_phrase():
    from backend.services.cast_lock import bible_for_lock
    bible = "A tall woman, a small swallow on her hand, 1.5 inch hoops; a green coat."
    who = _member("Ruby", bible)
    assert bible_for_lock(who, max_chars=None) == bible
    assert bible_for_lock(who, max_chars=30) == "A tall woman"
    assert bible_for_lock(who, max_chars=50) == "A tall woman, a small swallow on her hand"
    assert bible_for_lock(_member("Ruby", "one two three four"), max_chars=10) == "one two"
    assert bible_for_lock(who, max_chars=0) == ""


def test_only_the_measured_family_reads_a_whole_bible():
    from backend.services.cast_lock import bible_max_chars
    from backend.services.media_model_registry import IMAGE_FAMILY_SPECS
    assert bible_max_chars("zimage") is None and bible_max_chars("zimage-turbo") is None
    assert {bible_max_chars(f) for f in IMAGE_FAMILY_SPECS if f != "zimage"} == {480}
    assert {bible_max_chars(f, members=2) for f in IMAGE_FAMILY_SPECS} == {480}


def test_the_request_keeps_its_room_and_the_bibles_share_the_rest():
    from backend.services.cast_lock import lock_that_fits
    def words(text):
        return len(text.split())
    request = "two friends on a pier at dawn, fishing boats behind them"
    long, other = _member("Ruby", "coral mark, " * 200), _member("Kit", "pearl mark, " * 200)

    def prompt(members, limit, text=request):
        return apply_lock(text, lock_that_fits(members, text, max_chars=None, token_limit=limit, count=words))

    assert prompt([long], None).count("coral mark") == 200
    assert prompt([long], 1000).count("coral mark") == 200
    one = prompt([long], 120)
    assert one.endswith(request) and words(one) <= 120 and one.count("coral mark") > 40
    two = prompt([long, other], 120)
    assert two.endswith(request) and words(two) <= 120
    assert abs(two.count("coral mark") - two.count("pearl mark")) <= 3 and two.count("pearl mark") > 15
    # A short bible leaves the rest to the other.
    assert prompt([long, _member("Kit", "pearl mark")], 120).count("coral mark") > two.count("coral mark") + 10
    # A request that fills the prompt keeps all of it; the trigger and class stay.
    full = prompt([long], 120, "boat " * 114)
    assert full.startswith("a photo of Rubytok, woman, boat") and full.count("boat") == 114 and "red hair" not in full


def test_full_body_eases_the_default_strength_only(monkeypatch):
    from backend.services import cast_lock

    monkeypatch.setattr(cast_lock, "_setting_float", lambda key: None)
    assert cast_lock.full_body_lora_strength("zimage-turbo", 0.9) == cast_lock.FULL_BODY_ZIMAGE_STRENGTH
    assert cast_lock.full_body_lora_strength("zimage-turbo", 0.6) == 0.6
    assert cast_lock.full_body_lora_strength("flux-dev", 0.9) == 0.9
    monkeypatch.setattr(cast_lock, "_setting_float", lambda key: 1.1)
    assert cast_lock.full_body_lora_strength("zimage-turbo", 1.1) == 1.1


def test_stacked_zimage_loras_share_the_default_strength():
    from backend.services.cast_lock import stacked_lora_strength

    single = DEFAULT_ZIMAGE_STRENGTH
    assert stacked_lora_strength("zimage-turbo", single, 1) == single
    assert abs(stacked_lora_strength("zimage-turbo", single, 2) - 0.6) < 1e-9
    assert abs(stacked_lora_strength("zimage-turbo", single, 3) - 0.45) < 1e-9
    assert abs(stacked_lora_strength("zimage-turbo", single, 5) - 0.27) < 1e-9


def test_stacking_keeps_strength_for_unmeasured_families():
    from backend.services.cast_lock import stacked_lora_strength

    assert stacked_lora_strength("sdxl", DEFAULT_SDXL_STRENGTH, 3) == DEFAULT_SDXL_STRENGTH
    assert stacked_lora_strength("flux-dev", DEFAULT_FLUX_DEV_STRENGTH, 2) == DEFAULT_FLUX_DEV_STRENGTH
