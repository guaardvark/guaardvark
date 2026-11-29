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
