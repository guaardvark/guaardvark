"""cane.moves.lettering: the graphics, built for real with skia and read back as pixels."""
import json

import pytest

pytestmark = pytest.mark.render
skia = pytest.importorskip("skia")
np = pytest.importorskip("numpy")

from cane.moves import lettering as L  # noqa: E402
from cane.render import PLACEMENT_KEYS  # noqa: E402
from cane.style import load_catalog, load_style, style_files  # noqa: E402

YELLOW, RED, BLACK, WHITE, GREEN = (255, 229, 0), (225, 6, 0), (0, 0, 0), (255, 255, 255), (0, 255, 0)


def pixels(element):
    return L.to_rgba(element.image)


def count(rgba, rgb):
    """Fully opaque pixels of exactly this colour."""
    return int(((rgba[..., :3] == rgb).all(axis=-1) & (rgba[..., 3] == 255)).sum())


def columns(rgba, rgb):
    xs = np.nonzero(((rgba[..., :3] == rgb).all(axis=-1) & (rgba[..., 3] == 255)).any(axis=0))[0]
    return int(xs.min()), int(xs.max())


# --------------------------------------------------------------------------- helpers

def test_colours_are_hex_strings_or_rgb_lists():
    assert L.colour("#FFE500") == L.colour("ffe500") == L.colour([255, 229, 0]) == skia.Color(255, 229, 0)
    assert L.colour([1.9, 2, 3, 99]) == skia.Color(1, 2, 3)


def test_sizes_scale_but_never_vanish():
    assert L._px(0, 4.0) == 0
    assert L._px(10, 0.5) == 5 and L._px(10, 2.0) == 20
    assert L._px(6, 0.01) == 1   # a stroke stays one pixel wide at any export size


def test_a_font_that_is_not_in_assets_is_an_error():
    with pytest.raises(FileNotFoundError):
        L.typeface("NoSuchFont.ttf")


def test_shaped_text_advances_with_its_length_and_its_size():
    one = L.shaped("SALE", "Anton-Regular.ttf", 100)[1]
    two = L.shaped("SALE SALE", "Anton-Regular.ttf", 100)[1]
    big = L.shaped("SALE", "Anton-Regular.ttf", 200)[1]
    assert two > 2 * one > 0
    assert big == pytest.approx(2 * one)
    path = L.text_path("SALE", "Anton-Regular.ttf", 100)
    bounds = path.computeTightBounds()
    assert 0 <= bounds.left() < 10 and bounds.right() <= one + 1
    assert bounds.bottom() <= 2 and bounds.top() < -50   # baseline at y = 0, caps above it


def test_to_rgba_undoes_the_premultiplied_alpha():
    surf = skia.Surface.MakeRaster(skia.ImageInfo.MakeN32Premul(2, 2))
    surf.getCanvas().clear(skia.Color4f(1, 0, 0, 0.5))
    rgba = L.to_rgba(surf.makeImageSnapshot())
    assert rgba.shape == (2, 2, 4)
    assert rgba[0, 0, 0] >= 253 and tuple(rgba[0, 0, 1:3]) == (0, 0) and rgba[0, 0, 3] in (127, 128)


def test_rotating_keeps_the_whole_image():
    img = L.block("WIDE WORDS").image
    assert L._rotated(img, 0) is img
    turned = L._rotated(img, 90)
    assert turned.width() == pytest.approx(img.height() + 2, abs=1)
    assert turned.height() == pytest.approx(img.width() + 2, abs=1)
    assert int(L.to_rgba(turned)[..., 3].sum()) == pytest.approx(int(L.to_rgba(img)[..., 3].sum()), rel=0.01)


# --------------------------------------------------------------------------- block lettering

def test_block_draws_fill_stroke_outer_line_and_shadow():
    rgba = pixels(L.block("HI"))
    assert count(rgba, YELLOW) > 1000 and count(rgba, RED) > 1000 and count(rgba, BLACK) > 1000
    assert rgba[0, 0, 3] == 0 and rgba[-1, 0, 3] == 0   # clear around the letters
    fx0, fx1 = columns(rgba, YELLOW)
    sx0, sx1 = columns(rgba, RED)
    assert sx0 < fx0 and fx1 < sx1                       # the stroke surrounds the fill
    assert L.block("HI").tilt == 0.0


def test_block_colours_come_from_its_parameters():
    rgba = pixels(L.block("HI", fill="#00FF00", stroke="#FFFFFF"))
    assert count(rgba, GREEN) > 1000 and count(rgba, WHITE) > 1000 and count(rgba, YELLOW) == 0


def test_the_shadow_adds_exactly_its_offset_to_the_canvas():
    flat, deep = L.block("HI", shadow=(0, 0)), L.block("HI", shadow=(14, 16))
    assert (deep.width - flat.width, deep.height - flat.height) == (14, 16)
    # The shadow falls down and to the right: the last columns hold only black.
    right = pixels(deep)[:, -10:]
    assert count(right, BLACK) > 0 and count(right, RED) == 0


def test_the_outer_line_can_be_left_off():
    with_line, without = L.block("HI", shadow=(0, 0)), L.block("HI", shadow=(0, 0), outer_w=0)
    assert (with_line.width - without.width, with_line.height - without.height) == (12, 12)
    assert count(pixels(without), BLACK) == 0


def test_block_scales_with_the_export():
    one, two = L.block("HI", scale=1.0), L.block("HI", scale=2.0)
    assert two.width == pytest.approx(2 * one.width, abs=6)
    assert two.height == pytest.approx(2 * one.height, abs=6)
    small = L.block("HI", scale=0.1)
    assert 0 < small.width < one.width / 5


def test_lines_stack_and_centre_on_each_other():
    one, two = L.block("WWWW", shadow=(0, 0)), L.block("I\nWWWW", shadow=(0, 0))
    assert two.width == one.width
    assert 1.7 * one.height < two.height < 2.1 * one.height
    rgba = pixels(two)
    top, bottom = rgba[: two.height // 2], rgba[two.height // 2:]
    (t0, t1), (b0, b1) = columns(top, YELLOW), columns(bottom, YELLOW)
    assert t1 - t0 < (b1 - b0) / 3
    assert (t0 + t1) / 2 == pytest.approx((b0 + b1) / 2, abs=2)


def test_the_same_block_is_built_once():
    assert L.block("ONCE").image is L.block("ONCE").image
    assert L.block("ONCE").image is not L.block("ONCE", size=171).image


# --------------------------------------------------------------------------- the other graphics

def test_starburst_is_a_square_around_its_radius_with_an_edge_ring():
    sb = L.starburst(radius=100, points=12, fill="#00FF00", edge="#FFFFFF", edge_w=10)
    assert (sb.width, sb.height) == (240, 240)   # the radius twice, plus room for the shadow
    rgba = pixels(sb)
    assert tuple(rgba[120, 120]) == (*GREEN, 255)
    assert tuple(rgba[120, 120 + 96]) == (*WHITE, 255)   # the tip at 0 degrees, inside the 10 px edge
    assert rgba[2, 2, 3] == 0
    assert count(rgba, BLACK) > 0                         # the offset shadow


def test_starburst_takes_no_text():
    assert L.GRAPHICS["starburst"]("ignored", radius=100).image is L.starburst(radius=100).image
    assert L.build("starburst", "ignored", {"radius": 100}, 1.0).image is L.starburst(radius=100).image


def test_badge_is_a_tilted_starburst_with_its_words_fitted_inside():
    badge = L.badge("NEW", radius=160)
    burst = L.starburst(radius=160)
    assert badge.tilt == -12.0 and L.badge("NEW", radius=160, tilt=5).tilt == 5.0
    assert (badge.width, badge.height) == (burst.width, burst.height)
    assert count(pixels(badge), WHITE) > 500 and count(pixels(burst), WHITE) == 0
    long = pixels(L.badge("EXTRAORDINARY VALUE", radius=160))
    x0, x1 = columns(long, WHITE)
    assert count(long, WHITE) > 100
    assert x1 - x0 <= 160 * 1.45 + 2                      # scaled down to fit the burst


def test_stamp_is_worn_the_same_way_for_the_same_seed():
    a, b, other = L.stamp("TESTED", seed=7), L.stamp("TESTED", seed=7), L.stamp("TESTED", seed=8)
    assert a.tilt == -9.0
    assert np.array_equal(pixels(a), pixels(b))
    assert (a.width, a.height) == (other.width, other.height)
    assert not np.array_equal(pixels(a), pixels(other))


def test_stamp_is_ink_on_a_white_halo_with_a_hollow_middle():
    rgba = pixels(L.stamp("OK", color="#00FF00"))
    assert count(rgba, GREEN) > 1000 and count(rgba, WHITE) > 1000
    assert rgba[0, 0, 3] == 0
    h, w = rgba.shape[:2]
    frame_gap = rgba[h // 2, 28:32]                        # between the frames (10-26 and 34-40 px in)
    assert (frame_gap[:, 3] > 0).all() and count(frame_gap[None], GREEN) == 0


def test_price_slash_strikes_the_old_price_above_the_new_one():
    el = L.price_slash("$99\n$0", slash="#00FF00")
    rgba = pixels(el)
    rows = np.nonzero(((rgba[..., :3] == GREEN).all(axis=-1) & (rgba[..., 3] == 255)).any(axis=1))[0]
    assert len(rows) > 5 and rows.max() < el.height * 0.45   # the slash sits on the old price, at the top
    assert count(rgba, WHITE) > 500 and count(rgba, YELLOW) > 500
    ys = np.nonzero((rgba[..., :3] == YELLOW).all(axis=-1).any(axis=1))[0]
    assert ys.min() > rows.min()                              # the new price is below


def test_price_slash_without_a_new_price_says_zero():
    assert L.price_slash("$99").width == L.price_slash("$99\n$0").width
    assert np.array_equal(pixels(L.price_slash("$99")), pixels(L.price_slash("$99\n$0")))


def test_ff_badge_is_block_lettering_with_arrows_in_front():
    assert np.array_equal(pixels(L.ff_badge()), pixels(L.block(">> FAST-FORWARD", size=64, fill="#FFFFFF",
                                                              stroke="#000000", stroke_w=6, shadow=(4, 5),
                                                              font="Bungee-Regular.ttf", outer_w=0)))
    assert L.ff_badge("X").width < L.ff_badge().width


# --------------------------------------------------------------------------- build, the catalog and the styles

def test_build_passes_parameters_through_and_ignores_placement_ones():
    built = L.build("block", "HI", {"size": 100, "shadow": [3, 4], "fill": "#00FF00", "rotate": -5, "spin_deg_s": 8}, 1.0)
    direct = L.block("HI", size=100, shadow=(3, 4), fill="#00FF00")
    assert np.array_equal(pixels(built), pixels(direct))


def test_build_without_text_uses_the_graphics_own_words():
    assert L.build("ff-badge", None, {}, 1.0).image is L.ff_badge().image
    assert L.build("ff-badge", None, {"text": "SKIP"}, 1.0).image is L.ff_badge("SKIP").image


def test_build_refuses_a_move_that_is_not_a_graphic():
    with pytest.raises(KeyError):
        L.build("lower-third", "X", {}, 1.0)


def test_every_ported_graphic_in_the_catalog_builds_from_its_catalog_parameters():
    ported = {name: m for name, m in load_catalog().items() if m["kind"] == "graphic" and m["status"] == "ported"}
    assert set(ported) == set(L.GRAPHICS)
    for name, move in ported.items():
        params = {k: v for k, v in move.get("params", {}).items() if k != "text"}   # as cane.render passes them
        el = L.build(name, "TEST\nIT", params, 0.25)
        assert el.width > 4 and el.height > 4 and pixels(el)[..., 3].any(), name


@pytest.mark.parametrize("path", style_files(), ids=lambda p: p.stem)
def test_every_preset_of_every_style_builds(path):
    catalog = load_catalog()
    for name, preset in load_style(path)["gx_style"]["graphics"].get("presets", {}).items():
        merged = {**catalog[preset["move"]].get("params", {}), **preset.get("params", {})}
        params = {k: v for k, v in merged.items() if k not in PLACEMENT_KEYS and k != "text"}
        json.dumps(params)   # element specs travel to the worker processes as JSON keys
        el = L.build(preset["move"], merged.get("text", "SAMPLE"), params, 1 / 6)
        assert pixels(el)[..., 3].any(), f"{path.stem}:{name}"
