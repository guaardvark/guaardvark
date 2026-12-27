import pytest

from cane.moves import motion


@pytest.mark.parametrize("name", sorted(motion.EASES))
def test_eases_start_at_0_end_at_1_and_clamp(name):
    assert motion.ease(name, 0) == pytest.approx(0)
    assert motion.ease(name, 1) == pytest.approx(1)
    assert motion.ease(name, -2) == pytest.approx(0)
    assert motion.ease(name, 5) == pytest.approx(1)


@pytest.mark.parametrize("enter", ["pop", "slam"])
def test_enter_curves_hidden_before_and_settled_after(enter):
    fn = motion.ENTER[enter]
    assert fn(-0.01) == 0.0
    assert fn(10.0) == 1.0


def test_pop_lands_at_its_peak():
    assert motion.pop(0.0, peak=1.4) == pytest.approx(1.4)


def test_shake_only_inside_its_window_and_repeatable():
    hits = [1.0]
    assert motion.shake(0.99, hits) == (0, 0)
    assert motion.shake(1.0 + 3 / 30, hits) == (0, 0)
    inside = motion.shake(1.01, hits, amp_px=20)
    assert inside == motion.shake(1.01, hits, amp_px=20)
    assert all(abs(v) <= 20 for v in inside)


@pytest.mark.parametrize("src", [(1920, 1080), (1080, 1920), (1000, 1000)])
@pytest.mark.parametrize("u", [0.0, 0.5, 1.0])
def test_punch_in_box_keeps_output_aspect_and_stays_on_the_source(src, u):
    sw, sh = src
    x0, y0, x1, y1 = motion.punch_in(sw, sh, 1080, 1920, u, frm=(0.5, 0.5, 1.0), to=(0.9, 0.1, 1.3))
    assert (x1 - x0) / (y1 - y0) == pytest.approx(1080 / 1920)
    assert x0 >= 0 and y0 >= 0 and x1 <= sw + 1e-6 and y1 <= sh + 1e-6


def test_punch_in_zoom_shrinks_the_box():
    full = motion.punch_in(1920, 1080, 1920, 1080, 0.0)
    tight = motion.punch_in(1920, 1080, 1920, 1080, 0.0, frm=(0.5, 0.5, 2.0))
    assert tight[2] - tight[0] == pytest.approx((full[2] - full[0]) / 2)


def test_default_punch_off_holds_the_frame():
    cam = motion.default_punch({"punch_in": {"on": "never"}})
    assert cam["from"] == cam["to"] == (0.5, 0.5, 1.0)


def test_default_punch_on_reads_the_style():
    cam = motion.default_punch({"punch_in": {"on": "every-shot", "zoom_from": 1.0, "zoom_to": 1.2,
                                             "drift": (0.1, 0.0), "ease": "linear"}})
    assert cam["to"] == (0.6, 0.5, 1.2)
    assert cam["ease"] == "linear"


def test_white_flash_steps_down_then_stops():
    levels = [motion.white_flash(i / 30 + 0.001) for i in range(4)]
    assert levels == [0.85, 0.5, 0.2, 0.0]
    assert motion.white_flash(-0.1) == 0.0
