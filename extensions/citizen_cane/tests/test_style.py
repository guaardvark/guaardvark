import copy

import pytest

from cane.ledger import check_ledger, load_ledger
from cane.style import (check_catalog, check_style, load_catalog, load_style, referenced_assets,
                        style_files)


def errors(problems):
    return [p for p in problems if p.severity == "error"]


@pytest.mark.parametrize("path", style_files(), ids=lambda p: p.stem)
def test_every_shipped_style_checks_clean(path):
    assert errors(check_style(load_style(path), name=path.name)) == []


def test_catalog_names_only_functions_that_exist():
    assert check_catalog(load_catalog()) == []


def test_ledger_has_a_row_for_every_asset():
    used = [a for p in style_files() for a in referenced_assets(load_style(p))]
    assert errors(check_ledger(load_ledger(), used)) == []


def test_release_check_refuses_assets_still_under_review():
    used = [a for p in style_files() for a in referenced_assets(load_style(p))]
    review = [r for r in load_ledger() if r.get("ship") != "yes" and r.get("path") in used]
    if not review:
        pytest.skip("every used asset is cleared to ship")
    assert errors(check_ledger(load_ledger(), used, release=True))


def check(style):
    return [p.message for p in errors(check_style(style, name="car-wash-infomercial.json"))]


def test_transition_shares_must_sum_to_one(car_wash):
    s = copy.deepcopy(car_wash)
    s["gx_style"]["transitions"]["mix"]["hard-cut"] = 0.5
    assert any("sum to" in m for m in check(s))


def test_every_style_keeps_the_dead_air_rule(car_wash):
    s = copy.deepcopy(car_wash)
    s["gx_style"]["rules"] = [r for r in s["gx_style"]["rules"] if r["check"] != "dead-air"]
    assert any("dead-air" in m for m in check(s))


def test_odd_export_sizes_are_refused(car_wash):
    s = copy.deepcopy(car_wash)
    s["gx_style"]["export"]["presets"]["short-1080p30"]["w"] = 1081
    assert any("even" in m for m in check(s))


def test_file_name_must_match_the_style_id(car_wash):
    assert any("does not match" in p.message
               for p in check_style(car_wash, name="something-else.json"))


def test_unknown_move_is_reported(car_wash):
    s = copy.deepcopy(car_wash)
    s["gx_style"]["transitions"]["default"] = "no-such-move"
    s["gx_style"]["transitions"]["mix"] = {"no-such-move": 1.0}
    assert any("not in moves/catalog.json" in m for m in check(s))


def test_misspelt_key_fails_the_schema(car_wash):
    s = copy.deepcopy(car_wash)
    s["gx_style"]["pacingg"] = s["gx_style"].pop("pacing")
    assert check(s)


def test_missing_asset_is_reported(car_wash, tmp_path):
    assert any("does not exist" in p.message
               for p in check_style(car_wash, name="car-wash-infomercial.json", assets_dir=tmp_path))
