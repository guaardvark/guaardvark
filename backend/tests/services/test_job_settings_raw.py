"""A job shows the exact request it was saved with, and a finished batch can run again."""

from types import SimpleNamespace

import pytest

from backend.services import job_handoff, job_settings
from backend.services.job_request_view import MASK, is_secret_key, mask_and_trim
from backend.services.job_types import JobKind


def test_raw_request_masks_secrets_and_truncates_blobs():
    blob = "A" * 5000
    saved = {
        "prompt": "a red bicycle",
        "api_key": "sk-123",
        "apiKey": "sk-456",
        "hf_token": "hf_abc",
        "DB_PASSWORD": "hunter2",
        "client_secret": "s",
        "keyframes": [1, 2, 3],
        "keyscale": "C major",
        "monkey": "kept",
        "nested": {"session": {"refresh_token": "r"}, "images": [{"data": blob}]},
        "empty_key": "",
        "api_keys": ["k1", "k2"],
        "Authorization": "Bearer abc",
        "Cookie": "session=1",
        "has_key": False,
        "credentials": {"user": "u"},
        "auth": "x",
        "passwd": "p",
        "passphrase": "pp",
        "cookies": "c=1",
        "oauth_provider": "kept",
        "max_tokens": 512,
    }
    out = mask_and_trim(saved)
    assert out["prompt"] == "a red bicycle"
    for key in ("api_key", "apiKey", "hf_token", "DB_PASSWORD", "client_secret"):
        assert out[key] == MASK
    assert out["nested"]["session"]["refresh_token"] == MASK
    assert out["keyframes"] == [1, 2, 3]
    assert out["keyscale"] == "C major"
    assert out["monkey"] == "kept"
    assert out["empty_key"] == ""
    assert out["api_keys"] == MASK and out["Authorization"] == MASK and out["Cookie"] == MASK
    for key in ("credentials", "auth", "passwd", "passphrase", "cookies"):
        assert out[key] == MASK
    assert out["oauth_provider"] == "kept"
    # A flag is not a credential, and a token count is not either.
    assert out["has_key"] is False
    assert out["max_tokens"] == 512
    assert out["nested"]["images"][0]["data"] == "<5 KB omitted>"
    # The saved request itself is left as it was.
    assert saved["api_key"] == "sk-123" and saved["nested"]["images"][0]["data"] == blob
    assert mask_and_trim("x" * 2048) == "x" * 2048
    assert mask_and_trim("x" * 2049) == "<3 KB omitted>"


@pytest.mark.parametrize("name, secret", [
    ("key", True), ("api_key", True), ("apikey", True), ("APIKey", True), ("access_token", True),
    ("secretValue", True), ("password", True), ("keyframes", False), ("monkey", False), ("keyscale", False),
    ("max_tokens", False), ("passwords_hint", True), ("api_keys", True), ("Authorization", True),
    ("bearer_value", True), ("Cookie", True), ("client_secrets", True), ("tokens", False),
])
def test_secret_keys_are_whole_words(name, secret):
    assert is_secret_key(name) is secret


_VIDEO_SAVED = {
    "mode": "text",
    "prompts": ["a heron lands on a pier", "a heron lands on a pier"],
    "item_ids": ["a", "b"],
    "params": {
        "model": "wan22-5b", "duration_frames": 120, "fps": 24, "width": 864, "height": 480,
        "num_inference_steps": 20, "enhance_prompt": True, "enhance_level": "full", "seed": None,
        "guides": [[], []], "last_frame_paths": [None, None], "subject_ids": [], "ui_config": {"k": 1},
        "metadata": {"display_name": "a heron…", "upscale": True, "steps_explicit": True, "source": "page"},
    },
}

_IMAGE_SAVED = {
    "mode": "text",
    "prompts": ["a lemon on slate"] * 2,
    "params": {
        "model": "moss-image", "style": "technical", "width": 1024, "height": 1024, "steps": 25,
        "adapters": [{"id": "ink", "strength": 0.8}],
        "ui_config": {
            "params": {"model": "moss-image", "steps": 25, "quality_preset": "standard"},
            "seedText": "42", "castSubjectIds": [3], "adapters": ["ink"], "textEncoders": [],
            "negativePrompt": "blurry",
        },
    },
}


def _fake_generators(monkeypatch):
    from backend.services import batch_image_generator, batch_video_generator

    video = SimpleNamespace(get_batch_status=lambda bid: SimpleNamespace(retry_data=_VIDEO_SAVED))
    images = SimpleNamespace(find_batch_status=lambda bid: SimpleNamespace(retry_data=_IMAGE_SAVED, kind="image"))
    monkeypatch.setattr(batch_video_generator, "get_batch_video_generator", lambda: video)
    monkeypatch.setattr(batch_image_generator, "get_batch_image_generator", lambda: images)


def test_batch_settings_are_rerunnable(monkeypatch):
    _fake_generators(monkeypatch)

    video = job_settings.settings_for(JobKind.VIDEO_GEN, "VideoBatch_1")
    job = video["job"]
    assert (job["type"], job["variant"]) == ("video_batch", "text")
    body = job["request"]
    assert body["prompts"] == _VIDEO_SAVED["prompts"]
    assert body["model"] == "wan22-5b" and body["enhance"] == "full"
    # Options the route reads from the top of the body come out of metadata.
    assert body["upscale"] is True and body["steps_explicit"] is True
    assert body["metadata"] == {"source": "page"}
    assert "enhance_level" not in body and "item_ids" not in body
    assert job["stale_on_edit"] == ["ui_config"]
    # The raw view is the saved settings, every key.
    assert video["request_raw"]["item_ids"] == ["a", "b"]
    assert video["request_raw"]["params"]["seed"] is None
    names = [f["name"] for f in video["fields"]]
    assert names[0] == "prompts" and "model" in names
    job_handoff.check_request(job["type"], job["request"], job["variant"], job["path"])

    image = job_settings.settings_for(JobKind.IMAGE_BATCH, "ImageBatch_1")
    job = image["job"]
    assert (job["type"], job["variant"]) == ("image_batch", "prompts")
    body = job["request"]
    assert body["prompts"] == _IMAGE_SAVED["prompts"]
    assert body["seed"] == 42 and body["subject_ids"] == [3] and body["negative_prompt"] == "blurry"
    assert body["adapters"] == [{"id": "ink", "strength": 0.8}] and body["auto_cast"] is False
    assert body["quality_preset"] == "standard"
    assert image["adjust"] == {"path": "/batch-images", "query": {"retry": "ImageBatch_1"}}
    job_handoff.check_request(job["type"], job["request"], job["variant"], job["path"])


def test_a_reference_board_batch_stays_read_only():
    saved = {"mode": "text", "prompts": ["p"], "params": {"model": "m", "item_metadata": {"ref_images": ["/a.png"]}}}
    assert job_settings.video_batch_request(saved) is None
    assert job_settings.image_batch_request({"mode": "image", "prompts": []}) is None


def test_every_job_kind_has_a_reader_or_a_message():
    for kind in JobKind:
        assert kind in job_settings._READERS or kind in job_settings._NO_SETTINGS, kind
    for kind in job_settings._NO_SETTINGS:
        answer = job_settings.settings_for(kind, "anything")
        assert answer["no_settings"] == "kind" and answer["fields"] == []


def test_batch_editor_always_offers_seed_and_negative_prompt(monkeypatch):
    _fake_generators(monkeypatch)

    video = job_settings.settings_for(JobKind.VIDEO_GEN, "VideoBatch_1")
    fields = {f["name"]: f for f in video["fields"]}
    # Saved as null or empty, so only the declared fields show them.
    for name in ("seed", "negative_prompt", "guidance_scale", "lora_name"):
        assert name in fields, name
    assert fields["seed"]["type"] == "int" and fields["seed"]["is_set"] is False

    image = job_settings.settings_for(JobKind.IMAGE_BATCH, "ImageBatch_1")
    names = [f["name"] for f in image["fields"]]
    assert names[:3] == ["prompts", "negative_prompt", "seed"]


def test_image_retry_data_keeps_sent_settings():
    from backend.services.batch_image_generator import BatchImageRequest, BatchPrompt, default_retry_data, sent_settings

    body = {
        "prompts": ["a lemon on slate"], "negative_prompt": "blurry", "seed": 7, "subject_ids": [3],
        "text_encoders": ["t5-big"], "steps_explicit": True, "quality_preset": "high", "model": "moss-image",
        "guidance": None,
    }
    sent = sent_settings(body)
    assert sent == {"negative_prompt": "blurry", "seed": 7, "subject_ids": [3], "text_encoders": ["t5-big"],
                    "steps_explicit": True, "quality_preset": "high"}
    request = BatchImageRequest(batch_id="b", prompts=[BatchPrompt(id="p1", prompt="a lemon on slate")],
                                output_dir="/out", sent_settings=sent)
    params = default_retry_data(request)["params"]
    for key, value in sent.items():
        assert params[key] == value, key
    # A request that sent none of them records none.
    bare = default_retry_data(BatchImageRequest(batch_id="b", prompts=[], output_dir="/out"))["params"]
    assert not set(bare) & set(sent)
    assert sent_settings({"prompts": ["x"], "seed": None}) == {}
