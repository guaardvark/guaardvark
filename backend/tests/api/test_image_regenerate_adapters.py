"""A Media-page Regenerate asks for the LoRAs the original request sent."""

from backend.api.media_recipe_api import image_regenerate_body

META = {"original_prompt": "a cat", "seed_used": 5}


def _body(cfg):
    return image_regenerate_body(META, {"params": {"ui_config": cfg}}, same_seed=True)


def test_sends_the_recorded_adapters_not_every_pick():
    # Gouache was picked on Z-Image; the render was on Krea 2 and sent only k2.
    body = _body({"params": {"model": "krea2-turbo"}, "selectedAdapters": ["gouache", "k2"], "adapters": ["k2"]})
    assert body["adapters"] == [{"id": "k2"}]


def test_sends_none_when_the_request_sent_none():
    # A pick for another family, or a cast render: the request sent no LoRAs.
    body = _body({"params": {"model": "krea2-turbo"}, "selectedAdapters": ["gouache"], "adapters": []})
    assert "adapters" not in body


def test_older_snapshots_fall_back_to_the_picks():
    body = _body({"params": {"model": "zimage-turbo"}, "selectedAdapters": ["gouache"]})
    assert body["adapters"] == [{"id": "gouache"}]


def test_rendered_strengths_win_over_the_snapshot_ids():
    # The batch recorded the strength the stack rendered at; the snapshot has only ids.
    rd = {"params": {"ui_config": {"params": {"model": "krea2-turbo"}, "adapters": ["k2"]},
                     "adapters": [{"id": "k2", "strength": 0.85}]}}
    body = image_regenerate_body(META, rd, same_seed=True)
    assert body["adapters"] == [{"id": "k2", "strength": 0.85}]


def test_a_batch_sent_without_a_snapshot_keeps_its_loras():
    rd = {"params": {"model": "zimage-turbo", "adapters": [{"id": "g", "strength": 0.9}, {"id": "h", "scale": 0.5}]}}
    body = image_regenerate_body(META, rd, same_seed=False)
    assert body["adapters"] == [{"id": "g", "strength": 0.9}, {"id": "h", "strength": 0.5}]


def test_snapshot_entries_with_a_strength_keep_it():
    body = _body({"params": {"model": "krea2-turbo"}, "adapters": [{"id": "k2", "strength": 0.6}]})
    assert body["adapters"] == [{"id": "k2", "strength": 0.6}]



def test_the_batch_request_takes_the_rendered_adapters():
    from backend.services.batch_image_generator import _BATCH_REQUEST_PARAMS

    # queue_prompts_batch records them as params["adapters"]; the factories forward
    # only request fields, so without the field they would never reach retry_data.
    assert "adapters" in _BATCH_REQUEST_PARAMS
