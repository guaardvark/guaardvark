"""An outpaint's join: the reference in its place, misses told from matches, the photo's pixels kept."""
import numpy as np
import pytest
from PIL import Image

from backend.services import outpaint_join as join

cv2 = pytest.importorskip("cv2")


def _stripes(width, height, period=40, shift=0):
    """Upright dark and light stripes, so a sideways step at a top or bottom join is a mismatch."""
    at = (np.arange(width) + shift) // (period // 2) % 2
    row = np.where(at[:, None], np.array([40, 60, 110]), np.array([200, 195, 185])).astype(np.uint8)
    return np.broadcast_to(row, (height, width, 3)).copy()


def _expanded(photo, canvas, margin):
    """A model's canvas at full size: the photo in place, ``margin`` everywhere else."""
    out = margin.copy()
    out[canvas.top:canvas.top + canvas.height, canvas.left:canvas.left + canvas.width] = photo
    return Image.fromarray(out)


@pytest.mark.parametrize("pad, box", [
    (dict(left=100, right=100, top=100, bottom=100), (0, 0, 800, 600)),
    (dict(bottom=200), (0, 200, 800, 600)),      # the lower part sits at the canvas's middle
    (dict(top=200), (0, 0, 800, 400)),
    (dict(left=300, right=100), (0, 0, 600, 600)),
    (dict(bottom=600), (0, 390, 800, 600)),      # never less than a third of the photo
])
def test_the_reference_is_the_part_of_the_photo_centered_on_the_canvas(pad, box):
    photo = Image.fromarray(np.dstack([np.tile(np.linspace(0, 255, 800), (600, 1)), np.tile(np.linspace(0, 255, 600)[:, None], (1, 800)),
                                       np.zeros((600, 800))]).astype(np.uint8))
    canvas = join.Canvas.around(photo, pad)
    size = canvas.sampled(0.5)
    shown = join.reference(photo, canvas, size)
    k = size[0] / canvas.size[0]
    assert abs(shown.width - (box[2] - box[0]) * k) <= 16 and abs(shown.height - (box[3] - box[1]) * k) <= 16
    want = np.asarray(photo.crop(box).resize(shown.size, Image.LANCZOS)).astype(int)
    assert np.abs(np.asarray(shown).astype(int) - want).max() <= 2


def test_the_mask_paints_the_margins_and_a_soft_strip_of_the_photo():
    canvas = join.Canvas(600, 400, left=200)
    m = np.asarray(join.mask(canvas, canvas.size))[200, :, 0]
    assert (m[:200 + join.REACH] == 255).all() and (m[200 + 2 * join.REACH:] == 0).all()
    assert 0 < m[200 + join.REACH + join.REACH // 2] < 255


def test_a_step_at_the_join_is_told_from_lines_that_go_on():
    photo = _stripes(600, 400)
    canvas = join.Canvas(600, 400, bottom=200)
    good = _expanded(photo, canvas, _stripes(600, 600))
    stepped = _expanded(photo, canvas, _stripes(600, 600, shift=18))
    assert join.mismatch(good, Image.fromarray(photo), canvas) < 1
    assert join.mismatch(stepped, Image.fromarray(photo), canvas) > 3


def test_a_plain_area_in_another_shade_is_toned_and_not_counted_as_a_miss():
    sky = Image.new("RGB", (600, 400), (120, 125, 130))
    canvas = join.Canvas.around(sky, {"top": 200, "left": 100})
    painted = Image.new("RGB", canvas.size, (155, 160, 165))
    assert join.mismatch(painted, sky, canvas) < 1
    out = np.asarray(join.lay_back(painted, sky, canvas)).astype(int)
    assert np.abs(out[150:250, 150:600] - (120, 125, 130)).max() <= 4


def test_the_photo_keeps_its_own_pixels_and_the_margin_takes_its_tone():
    rng = np.random.default_rng(1)
    photo = Image.fromarray((120 + rng.normal(0, 6, (400, 600, 3))).clip(0, 255).astype(np.uint8))
    canvas = join.Canvas.around(photo, {"right": 200})
    painted = Image.new("RGB", canvas.size, (128, 114, 120))
    out = np.asarray(join.lay_back(painted, photo, canvas))
    assert out.shape == (400, 800, 3)
    kept = 600 - join.REACH
    assert (out[:, :kept] == np.asarray(photo)[:, :kept]).all()
    assert np.abs(out[:, 610:640].mean((0, 1)) - 120).max() < 1.5


def test_texture_is_carried_over_and_a_line_is_not():
    rng = np.random.default_rng(2)
    grass = np.dstack([c + cv2.GaussianBlur(rng.normal(0, 60, (400, 600)), (0, 0), 1) for c in (70, 110, 40)]).clip(0, 255).astype(np.uint8)
    wire = np.full((400, 600, 3), 200, np.uint8)
    wire[:, 296:299] = 90
    for photo, color, changes in ((grass, (70, 110, 40), True), (wire, (200, 200, 200), False)):
        canvas = join.Canvas(600, 400, top=150)
        painted = Image.new("RGB", canvas.size, color)
        plain, grained = (np.asarray(join.lay_back(painted, Image.fromarray(photo), canvas, grain=g)).astype(int)[:100]
                          for g in (False, True))
        most = np.abs(grained - plain).max()
        assert most > 15 if changes else most <= 2


def test_a_margin_longer_than_the_photo_still_fits():
    photo = Image.new("RGB", (300, 300), (90, 120, 60))
    canvas = join.Canvas.around(photo, {"left": 700})
    size = canvas.sampled(0.5)
    start = join.start(photo, canvas, size)
    assert start.size == size and join.lay_back(start, photo, canvas).size == (1000, 300)
