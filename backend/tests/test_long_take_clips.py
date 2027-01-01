"""Long takes made clip by clip: one stored clip per picture, each landing on
the next picture and the last running free. Local takes with real picture
files; nothing renders (the video call is replaced where a test needs one)."""
import json
from pathlib import Path

import pytest
from PIL import Image

from backend.services import long_shot


@pytest.fixture()
def takes(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    # No model looks at the pictures and no face is read unless a test says so.
    monkeypatch.setattr(long_shot, "describe_character", lambda path: None)
    monkeypatch.setattr(long_shot, "face_check_problem", lambda settings=None: "off in this test")
    # Whether this machine has the picture editor decides how a described picture is made; here it has none.
    monkeypatch.setattr(long_shot, "_edit_installed", lambda: False)
    return root


def png(folder, name, color=(40, 90, 160)):
    path = Path(folder) / f"{name}.png"
    Image.new("RGB", (64, 64), color).save(path)
    return str(path)


def pictures_take(folder, count, title="Hill"):
    return long_shot.create(title=title, pictures=[png(folder, f"p{i}", (20 * i % 255, 90, 160)) for i in range(count)])


def test_clip_layout_has_no_upper_limit():
    lay = long_shot.clip_layout(240)
    assert (lay["segments"], lay["keyframes"], lay["segment_s"]) == (240, 240, 5.0)
    assert lay["total_frames"] == 240 * 80 + 1


def test_new_takes_are_clip_by_clip():
    assert long_shot.default_settings()["engine"] == "clips"


def test_take_from_pictures_alone(takes, tmp_path):
    p = long_shot.create(title="Hill", pictures=[png(tmp_path, "a"), png(tmp_path, "b"), png(tmp_path, "c")])
    plan = p["plan"]
    assert p["status"] == "keyframes_ready" and p["duration_s"] == 15.0
    assert [k["source"] for k in plan["keyframes"]] == ["file"] * 3
    assert len(plan["segments"]) == 3 and all(s["status"] == "pending" for s in plan["segments"])
    assert len({r["id"] for r in plan["keyframes"] + plan["segments"]}) == 6
    assert all(str(takes) in k["path"] for k in plan["keyframes"])  # copied into the take
    assert long_shot.load(p["id"])["title"] == "Hill"


def test_one_picture_is_a_take(takes, tmp_path):
    p = long_shot.create(title="One", pictures=[png(tmp_path, "a")])
    assert p["duration_s"] == 5.0 and len(p["plan"]["segments"]) == 1


def test_needs_a_brief_or_a_picture(takes):
    with pytest.raises(long_shot.LongShotError, match="a brief or a picture"):
        long_shot.create(title="Empty")


def test_brief_take_counts_pictures_from_seconds(takes):
    p = long_shot.create("a walk", 25)
    assert p["layout"]["keyframes"] == 5 and p["layout"]["segments"] == 5


def test_brief_take_keeps_the_planner_limit(takes):
    with pytest.raises(long_shot.LongShotError, match="60"):
        long_shot.create("a walk", 65)


def test_prompt_leaves_out_an_empty_camera():
    assert "Camera:" not in long_shot._prompt({"camera": "", "look": "clay"}, "she waves")


def test_explicit_single_pass_is_unchanged(takes):
    p = long_shot.create("a walk", 20, settings={"engine": "single_pass"})
    assert p["layout"]["keyframes"] == 5 and p["layout"]["segments"] == 4


def _planner(monkeypatch):
    def choreograph(brief, layout, **kwargs):
        n = layout["keyframes"]
        assert layout["segments"] == n - 1
        return {"chat_model": "m", "continuity_reviewed": False, "title": "t", "move": "other", "camera": "c",
                "look": "l", **({"ending": "planned ending"} if kwargs.get("ending") else {}),
                "keyframes": [dict(index=i, t=i * 5.0, frame=f"planned k{i}", source="render", path=None,
                                   status="pending", error=None) for i in range(n)],
                "segments": [dict(index=i, motion=f"planned m{i}", path=None, status="pending", error=None,
                                  seed=None, render_s=None, by_hand=False) for i in range(n - 1)]}
    monkeypatch.setattr(long_shot, "choreograph", choreograph)
    monkeypatch.setattr(long_shot, "_caption", lambda path: "a caption")


def test_planned_take_has_a_clip_for_every_picture(takes, monkeypatch):
    _planner(monkeypatch)
    p = long_shot.run_plan(long_shot.create("a walk", 15)["id"])
    assert p["status"] == "planned", p.get("error")
    plan = p["plan"]
    assert len(plan["keyframes"]) == 3 and len(plan["segments"]) == 3
    assert [s["motion"] for s in plan["segments"]] == ["planned m0", "planned m1", "planned ending"]
    assert "ending" not in plan
    assert all(r.get("id") for r in plan["keyframes"] + plan["segments"])


def test_planned_five_seconds_is_one_picture(takes, monkeypatch):
    _planner(monkeypatch)
    p = long_shot.run_plan(long_shot.create("a walk", 5)["id"])
    assert p["status"] == "planned", p.get("error")
    assert len(p["plan"]["keyframes"]) == 1
    assert [s["motion"] for s in p["plan"]["segments"]] == ["planned m0"]


# ── what a clip was made from decides its state ──────────────────────────

@pytest.fixture()
def take3(takes, tmp_path):
    return pictures_take(tmp_path, 3)


def made(take, i):
    """Store a clip for row ``i`` as a render would: a file, and what it was made from."""
    p = long_shot.load(take["id"])
    path = long_shot.project_dir(p["id"]) / "segments" / f"seg{i}_{len(list((long_shot.project_dir(p['id']) / 'segments').iterdir()))}.mp4"
    path.write_bytes(b"clip")
    p["plan"]["segments"][i].update(path=str(path), made_from=long_shot.clip_inputs(p, i), status="done")
    return long_shot.save(p)


def states(p):
    return [long_shot.clip_state(p, i) for i in range(len(p["plan"]["segments"]))]


def test_a_clip_not_rendered_is_not_made(take3):
    assert states(long_shot.load(take3["id"])) == ["not_made"] * 3


def test_last_clip_has_no_end_picture(take3):
    p = long_shot.load(take3["id"])
    assert long_shot.clip_inputs(p, 1)["end"] == p["plan"]["keyframes"][2]["path"]
    assert long_shot.clip_inputs(p, 2)["end"] is None


def test_untouched_clip_is_ready(take3):
    made(take3, 0)
    assert long_shot.clip_state(long_shot.load(take3["id"]), 0) == "ready"


def test_changed_note_only_touches_its_clip(take3):
    for i in range(3):
        made(take3, i)
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "motion": "she turns"}]})
    assert states(p) == ["ready", "out_of_date", "ready"]
    assert [s["status"] for s in p["plan"]["segments"]] == ["done", "stale", "done"]
    assert Path(p["plan"]["segments"][1]["path"]).is_file()


def test_note_typed_back_is_ready_again(take3):
    for i in range(3):
        made(take3, i)
    long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "motion": "she turns"}]})
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "motion": ""}]})
    assert long_shot.clip_state(p, 1) == "ready" and p["plan"]["segments"][1]["status"] == "done"


def test_replaced_picture_touches_the_clips_on_both_sides(take3, tmp_path):
    for i in range(3):
        made(take3, i)
    p = long_shot.update_plan(take3["id"], {"keyframes": [{"index": 1, "path": png(tmp_path, "new")}]})
    assert states(p) == ["out_of_date", "out_of_date", "ready"]


def test_missing_file_reads_as_not_made(take3):
    made(take3, 0)
    Path(long_shot.load(take3["id"])["plan"]["segments"][0]["path"]).unlink()
    assert long_shot.clip_state(long_shot.load(take3["id"]), 0) == "not_made"


def test_look_change_touches_every_clip(take3):
    for i in range(3):
        made(take3, i)
    p = long_shot.update_plan(take3["id"], {"look": "watercolor"})
    assert states(p) == ["out_of_date"] * 3


def test_size_change_touches_every_clip(take3):
    for i in range(3):
        made(take3, i)
    p = long_shot.update_plan(take3["id"], {"settings": {"size": "draft"}})
    assert states(p) == ["out_of_date"] * 3


def test_undo_brings_a_clip_back_without_a_render(take3):
    from backend.services import long_take_history
    for i in range(3):
        made(take3, i)
    long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "motion": "she turns"}]})
    p = long_take_history.change(take3["id"], "undo")
    assert states(p) == ["ready"] * 3 and p["plan"]["segments"][1]["status"] == "done"
    assert p["status"] == "keyframes_ready"  # its pictures are there: clips can be made


def test_whole_take_text_is_refused_on_a_clip_take(take3):
    with pytest.raises(long_shot.LongShotError, match="clip by clip"):
        long_shot.update_plan(take3["id"], {"motion": "one long move"})
    with pytest.raises(long_shot.LongShotError, match="clip by clip"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "frames": 44}]})


# ── adding, moving and removing pictures ─────────────────────────────────

def all_made(folder, count):
    take = pictures_take(folder, count)
    for i in range(count):
        made(take, i)
    return long_shot.load(take["id"])


def test_append_only_touches_the_last_clip(takes, tmp_path):
    take = all_made(tmp_path, 3)
    p = long_shot.edit_keyframes(take["id"], insert={"at": 3, "path": png(tmp_path, "d")})
    assert p["duration_s"] == 20.0 and len(p["plan"]["segments"]) == 4
    assert p["layout"]["keyframes"] == 4 and p["layout"]["segments"] == 4
    assert states(p) == ["ready", "ready", "out_of_date", "not_made"]


def test_delete_middle_touches_only_the_clip_before(takes, tmp_path):
    take = all_made(tmp_path, 3)
    p = long_shot.edit_keyframes(take["id"], delete=1)
    assert states(p) == ["out_of_date", "ready"] and p["duration_s"] == 10.0


def test_reorder_keeps_clips_whose_pictures_stayed_neighbours(takes, tmp_path):
    take = all_made(tmp_path, 4)
    p = long_shot.edit_keyframes(take["id"], order=[0, 1, 3, 2])
    assert states(p) == ["ready", "out_of_date", "out_of_date", "out_of_date"]


def test_a_note_travels_with_its_opening_picture(takes, tmp_path):
    take = pictures_take(tmp_path, 3)
    long_shot.update_plan(take["id"], {"segments": [{"index": 2, "motion": "the last one"}]})
    p = long_shot.edit_keyframes(take["id"], order=[2, 0, 1])
    assert [s["motion"] for s in p["plan"]["segments"]] == ["the last one", "", ""]
    assert [r["index"] for r in p["plan"]["segments"]] == [0, 1, 2]


def test_a_described_picture_waits_to_be_drawn(takes, tmp_path):
    take = all_made(tmp_path, 2)
    p = long_shot.edit_keyframes(take["id"], insert={"at": 2, "frame": "a red barn at dusk"})
    k = p["plan"]["keyframes"][2]
    assert (k["source"], k["status"], k["frame"]) == ("render", "pending", "a red barn at dusk") and k["id"]
    assert states(p) == ["ready", "waiting_picture", "waiting_picture"]
    assert Path(p["plan"]["segments"][1]["path"]).is_file()  # the free clip made before is kept


def test_last_picture_cannot_be_deleted(takes, tmp_path):
    take = pictures_take(tmp_path, 1)
    with pytest.raises(long_shot.LongShotError, match="at least one picture"):
        long_shot.edit_keyframes(take["id"], delete=0)


def test_append_is_allowed_while_clips_render(take3, tmp_path):
    long_shot.mark_running(take3["id"], "segments")
    p = long_shot.edit_keyframes(take3["id"], insert={"at": 3, "path": png(tmp_path, "d")})
    assert len(p["plan"]["keyframes"]) == 4 and p["status"] == "running"
    assert long_shot.load(take3["id"])["stage_started_at"] is not None  # the run keeps its claim


def test_other_edits_are_refused_while_clips_render(take3, tmp_path):
    long_shot.mark_running(take3["id"], "segments")
    with pytest.raises(long_shot.LongShotError, match="running"):
        long_shot.edit_keyframes(take3["id"], delete=0)
    with pytest.raises(long_shot.LongShotError, match="running"):
        long_shot.edit_keyframes(take3["id"], insert={"at": 1, "path": png(tmp_path, "mid")})


def test_dry_run_counts_and_saves_nothing(takes, tmp_path):
    take = all_made(tmp_path, 40)
    before = long_shot.load(take["id"])
    out = long_shot.update_plan(take["id"], {"settings": {"size": "draft"}}, dry_run=True)
    assert out["clips_to_remake"] == list(range(40)) and out["pictures_to_remake"] == [] and out["clips_kept"] == []
    assert long_shot.load(take["id"]) == before


def test_dry_run_of_a_note_names_one_clip(takes, tmp_path):
    take = all_made(tmp_path, 3)
    out = long_shot.update_plan(take["id"], {"segments": [{"index": 1, "motion": "she turns"}]}, dry_run=True)
    assert out["clips_to_remake"] == [1]


def test_plan_again_keeps_pictures_and_written_notes(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    long_shot.update_plan(take["id"], {"brief": "a walk", "segments": [{"index": 0, "motion": "she waves"}]})
    made(take, 0)
    _planner(monkeypatch)
    before = long_shot.load(take["id"])["plan"]
    p = long_shot.run_plan(take["id"])
    assert p["status"] in ("planned", "keyframes_ready"), p.get("error")
    plan = p["plan"]
    assert [k["path"] for k in plan["keyframes"]] == [k["path"] for k in before["keyframes"]]
    assert [k["source"] for k in plan["keyframes"]] == ["file"] * 3
    assert [s["motion"] for s in plan["segments"]] == ["she waves", "planned m1", "planned ending"]
    assert [s["id"] for s in plan["segments"]] == [s["id"] for s in before["segments"]]
    # A clip whose note was not rewritten is still the clip it was.
    assert states(p) == ["ready", "out_of_date", "out_of_date"]


@pytest.fixture()
def client(takes):
    from flask import Flask
    from backend.api import long_shot_api
    app = Flask(__name__)
    app.register_blueprint(long_shot_api.bp)
    return app.test_client()


def test_the_api_answers_a_dry_run_without_saving(client, tmp_path):
    take = all_made(tmp_path, 3)
    before = long_shot.load(take["id"])
    resp = client.patch(f"/api/long-shot/{take['id']}/plan", json={"look": "watercolor", "dry_run": True})
    answer = resp.get_json()
    assert resp.status_code == 200 and answer["clips_to_remake"] == [0, 1, 2] and answer["pictures_to_remake"] == []
    assert long_shot.load(take["id"]) == before


# ── making the clips ─────────────────────────────────────────────────────

class Renders(list):
    """Stands in for the video call: records what each clip was asked for and
    writes a file. ``on_call(n, fn)`` runs ``fn`` while the nth clip renders;
    ``fail_on(n)`` makes the nth call raise."""
    def __init__(self):
        super().__init__()
        self.hooks, self.failing = {}, set()

    def on_call(self, n, fn):
        self.hooks[n] = fn

    def fail_on(self, n):
        self.failing.add(n)

    def __call__(self, **kw):
        self.append(kw)
        n = len(self)
        if n in self.hooks:
            self.hooks[n]()
        if n in self.failing:
            raise long_shot.LongShotError("the card ran out of memory")
        kw["out_dir"].mkdir(parents=True, exist_ok=True)
        path = kw["out_dir"] / f"{kw['label']}_{n}.mp4"
        path.write_bytes(b"clip %d" % n)
        return str(path)


@pytest.fixture()
def renders(monkeypatch):
    r = Renders()
    monkeypatch.setattr(long_shot, "_render_clip", r)
    # These clips are not real video; the stitch has its own tests below.
    r.finished = []
    monkeypatch.setattr(long_shot, "finish_clips", lambda pid, **kw: r.finished.append(pid))
    return r


def test_make_clips_renders_each_once_last_one_free(take3, renders):
    p = long_shot.run_clips(take3["id"])
    assert [len(r["pinned"]) for r in renders] == [2, 2, 1]
    assert [r["pinned"][-1]["frame"] for r in renders[:2]] == [80, 80]
    assert [r["frames"] for r in renders] == [81, 81, 81]
    assert states(p) == ["ready"] * 3 and p["status"] != "running" and not p.get("error")
    assert renders.finished == [take3["id"]]  # with every clip ready the take is stitched


def test_a_second_press_renders_nothing(take3, renders):
    long_shot.run_clips(take3["id"])
    long_shot.run_clips(take3["id"])
    assert len(renders) == 3


def test_each_clip_is_told_its_own_note_and_the_look(take3, renders):
    long_shot.update_plan(take3["id"], {"look": "clay", "segments": [{"index": 1, "motion": "she turns"}]})
    long_shot.run_clips(take3["id"])
    assert "she turns" in renders[1]["prompt"] and "she turns" not in renders[0]["prompt"]
    assert all("clay" in r["prompt"] for r in renders)


def test_only_the_changed_clip_is_made_again(take3, renders):
    long_shot.run_clips(take3["id"])
    long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "motion": "he waves"}]})
    before = long_shot.load(take3["id"])["plan"]["segments"]
    p = long_shot.run_clips(take3["id"])
    after = p["plan"]["segments"]
    assert len(renders) == 4 and "he waves" in renders[3]["prompt"]
    assert [a["path"] for a in after[1:]] == [b["path"] for b in before[1:]]
    assert after[0]["versions"][0]["path"] == before[0]["path"] and Path(before[0]["path"]).is_file()


def test_redo_remakes_one_clip_and_keeps_the_earlier_one(take3, renders):
    long_shot.run_clips(take3["id"])
    first = long_shot.load(take3["id"])["plan"]["segments"][1]["path"]
    p = long_shot.run_clips(take3["id"], redo=1)
    seg = p["plan"]["segments"][1]
    assert len(renders) == 4 and seg["path"] != first
    assert seg["versions"][0]["path"] == first and Path(first).is_file()
    assert renders[3]["seed"] != renders[1]["seed"]
    assert states(p) == ["ready"] * 3


def test_pick_brings_back_the_earlier_clip_without_a_render(take3, renders):
    long_shot.run_clips(take3["id"])
    long_shot.run_clips(take3["id"], redo=1)
    seg = long_shot.load(take3["id"])["plan"]["segments"][1]
    p = long_shot.pick_clip(take3["id"], 1, seg["versions"][0]["id"])
    now = p["plan"]["segments"][1]
    assert now["path"] == seg["versions"][0]["path"] and len(renders) == 4
    assert now["versions"][0]["path"] == seg["path"]  # the newer one is kept in its place
    assert long_shot.clip_state(p, 1) == "ready"


def test_a_deleted_version_takes_its_file_with_it(take3, renders):
    long_shot.run_clips(take3["id"])
    long_shot.run_clips(take3["id"], redo=1)
    seg = long_shot.load(take3["id"])["plan"]["segments"][1]
    old = seg["versions"][0]
    p = long_shot.delete_clip_version(take3["id"], 1, old["id"])
    assert p["plan"]["segments"][1]["versions"] == [] and not Path(old["path"]).exists()
    assert Path(p["plan"]["segments"][1]["path"]).is_file()


def test_picture_appended_during_the_free_clip_gets_it_remade(take3, renders, tmp_path):
    renders.on_call(3, lambda: long_shot.edit_keyframes(take3["id"], insert={"at": 3, "path": png(tmp_path, "d")}))
    p = long_shot.run_clips(take3["id"])
    assert len(p["plan"]["segments"]) == 4 and states(p) == ["ready"] * 4
    assert [len(r["pinned"]) for r in renders] == [2, 2, 1, 2, 1]
    assert len(p["plan"]["segments"][2]["versions"]) == 1  # the free version is kept


def test_one_failed_clip_does_not_stop_the_rest(take3, renders):
    renders.fail_on(2)
    p = long_shot.run_clips(take3["id"])
    assert states(p) == ["ready", "failed", "ready"] and p["status"] == "failed"
    assert "Clip 2" in p["error"] and "out of memory" in p["error"]
    assert renders.finished == [take3["id"]]  # the clip ready from the start is joined; the stitch stops at the gap
    assert len(renders) == 3  # it is not tried again in the same run


def test_a_failed_clip_is_tried_on_the_next_press(take3, renders):
    renders.fail_on(2)
    long_shot.run_clips(take3["id"])
    p = long_shot.run_clips(take3["id"])
    assert states(p) == ["ready"] * 3 and len(renders) == 4


def test_stop_during_a_clip_keeps_the_clips_made_before(take3, renders):
    renders.on_call(2, lambda: long_shot.stop(take3["id"]))
    p = long_shot.run_clips(take3["id"])
    p = long_shot.load(take3["id"])
    assert p["status"] == "stopped" and states(p) == ["ready", "not_made", "not_made"]


def test_a_described_picture_is_drawn_before_its_clips(takes, tmp_path, renders, monkeypatch):
    take = pictures_take(tmp_path, 1)
    long_shot.edit_keyframes(take["id"], insert={"at": 1, "frame": "a red barn at dusk"})
    drawn = []

    def still(p, prompt, out, seed):
        drawn.append(prompt)
        Image.new("RGB", (64, 64), (200, 30, 30)).save(out)
        return out
    monkeypatch.setattr(long_shot, "_render_still", still)
    p = long_shot.run_clips(take["id"])
    assert len(drawn) == 1 and "a red barn at dusk" in drawn[0]
    assert states(p) == ["ready", "ready"] and renders[0]["pinned"][-1]["path"] == p["plan"]["keyframes"][1]["path"]


def test_stop_ends_the_picture_being_drawn(takes, tmp_path, renders, monkeypatch):
    import time
    from backend.services import gpu_resource_policy
    take = pictures_take(tmp_path, 1)
    long_shot.edit_keyframes(take["id"], insert={"at": 1, "frame": "a red barn at dusk"})
    ended = []

    def still(p, prompt, out, seed):
        long_shot.stop(take["id"])
        end = time.monotonic() + 10
        try:
            while time.monotonic() < end:  # the steps of a picture
                gpu_resource_policy.raise_if_stopped(None, "at a step")
                time.sleep(0.05)
        except gpu_resource_policy.RenderStopped:
            ended.append(True)
            raise
    monkeypatch.setattr(long_shot, "_render_still", still)
    long_shot.run_clips(take["id"])
    p = long_shot.load(take["id"])
    assert ended == [True] and renders == []
    assert p["status"] == "stopped" and not p.get("error")
    assert all(k["status"] != "failed" for k in p["plan"]["keyframes"])


def test_clips_route_starts_the_clips_task(client, take3, monkeypatch):
    started = []
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: started.append(a) or "task-1")
    resp = client.post(f"/api/long-shot/{take3['id']}/clips", json={"redo": 1})
    assert resp.status_code == 202
    assert started == [(take3["id"], "segments", "long_shot.clips", take3["id"], None, 1)]
    client.post(f"/api/long-shot/{take3['id']}/segments", json={"only": [0]})
    assert started[1] == (take3["id"], "segments", "long_shot.clips", take3["id"], [0], None)


# ── Finish: stitch what is stored ────────────────────────────────────────

import shutil
import subprocess

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed to write the clips")


def clip(folder, name, frames=9):
    """A real 64x64 clip at 16 fps."""
    path = Path(folder) / f"{name}.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=16",
                    "-frames:v", str(frames), "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


def real_take(folder, count, made_rows):
    take = pictures_take(folder, count)
    p = long_shot.load(take["id"])
    for i in made_rows:
        path = clip(long_shot.project_dir(p["id"]) / "segments", f"real{i}")
        p["plan"]["segments"][i].update(path=path, made_from=long_shot.clip_inputs(p, i), status="done")
    return long_shot.save(p)


@needs_ffmpeg
def test_join_many_clips_in_groups(tmp_path, monkeypatch):
    clips = [clip(tmp_path, f"c{i}") for i in range(40)]
    opened = []
    run = subprocess.run

    def counting(cmd, *a, **kw):
        if cmd[0] == "ffmpeg":
            opened.append(cmd.count("-i"))
        return run(cmd, *a, **kw)
    monkeypatch.setattr(long_shot.subprocess, "run", counting)
    out = long_shot.join_clips(clips, str(tmp_path / "out.mp4"))
    # No one encode holds more clips open than a group: a 20-minute take is 240 clips.
    assert max(opened) <= long_shot.JOIN_CHUNK
    assert out["frames"] == 40 * 9 - 39 == long_shot._probe(str(tmp_path / "out.mp4"))["frames"]
    assert out["seams"][:2] == [9, 17] and len(out["seams"]) == 39
    assert out["seams"][15] == 16 * 8 + 1  # the join between the first group and the second
    assert sorted(x.name for x in tmp_path.iterdir() if "out" in x.name) == ["out.mp4"]  # no parts left behind


@needs_ffmpeg
def test_many_clips_are_not_blended(tmp_path):
    clips = [clip(tmp_path, f"c{i}") for i in range(long_shot.JOIN_CHUNK + 1)]
    with pytest.raises(long_shot.LongShotError, match="blend"):
        long_shot.join_clips(clips, str(tmp_path / "out.mp4"), blend_frames=4)


@needs_ffmpeg
def test_finish_stops_at_the_first_gap(takes, tmp_path):
    take = real_take(tmp_path, 4, [0, 1, 3])
    p = long_shot.finish_clips(take["id"])
    assert (p["finish"]["status"], p["finish"]["clips"], p["finish"]["of"]) == ("done", 2, 4)
    assert long_shot._probe(p["final_path"])["frames"] == 17 and p["final_stale"] is False
    assert p["seams"]["rows"][0]["frame"] == 9


@needs_ffmpeg
def test_finish_twice_makes_one_video(takes, tmp_path, monkeypatch):
    monkeypatch.setattr(long_shot, "_smooth_joined", lambda pid, p, video, gpu: (video, None))
    take = real_take(tmp_path, 3, [0, 1, 2])
    first = long_shot.finish_clips(take["id"])
    again = long_shot.finish_clips(take["id"])
    assert again["final_path"] == first["final_path"] and again["status"] == "done"
    assert len(list(long_shot.project_dir(take["id"]).glob("long_take_*.mp4"))) == 1


@needs_ffmpeg
def test_finish_a_single_clip(takes, tmp_path):
    take = real_take(tmp_path, 1, [0])
    assert long_shot._probe(long_shot.finish_clips(take["id"])["final_path"])["frames"] == 9


def test_finish_with_nothing_made_says_so(take3):
    with pytest.raises(long_shot.LongShotError, match="first clip"):
        long_shot.finish_clips(take3["id"])


@needs_ffmpeg
def test_a_changed_clip_makes_the_stitched_video_out_of_date(takes, tmp_path):
    take = real_take(tmp_path, 2, [0, 1])
    long_shot.finish_clips(take["id"])
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 0, "motion": "he waves"}]})
    assert p["final_stale"] is True and Path(p["final_path"]).is_file()
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 0, "motion": ""}]})
    assert p["final_stale"] is False


@needs_ffmpeg
def test_making_the_last_clip_finishes_the_take(takes, tmp_path, monkeypatch):
    take = real_take(tmp_path, 2, [0])
    monkeypatch.setattr(long_shot, "_render_clip",
                        lambda **kw: clip(kw["out_dir"], kw["label"]))
    p = long_shot.run_clips(take["id"])
    assert p["status"] == "done" and p["finish"]["clips"] == 2 and Path(p["final_path"]).is_file()


def test_finish_route_starts_the_stitch(client, take3, monkeypatch):
    started = []
    monkeypatch.setattr(long_shot, "start_finish", lambda pid: started.append(pid) or long_shot.load(pid))
    resp = client.post(f"/api/long-shot/{take3['id']}/finish")
    assert resp.status_code == 202 and started == [take3["id"]]


def test_the_shared_take_renderer_refuses_a_clip_by_clip_take(tmp_path):
    with pytest.raises(long_shot.LongShotError, match="clip by clip"):
        long_shot.render_take(keyframes=["a.png", "b.png"], prompts=["pan"], settings={"engine": "clips"},
                              out_dir=tmp_path, owner="ls_test", frames_per_segment=81)


# ── what the API tells a client ──────────────────────────────────────────

def test_create_from_pictures_over_the_api(client, tmp_path, monkeypatch):
    from backend.api import long_shot_api
    monkeypatch.setattr(long_shot_api, "_resolve_image", lambda ref, mcp=False: (str(ref) if ref else None, None))
    started = []
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: started.append(a) or "task-1")
    resp = client.post("/api/long-shot", json={"title": "Hill", "pictures": [png(tmp_path, "a"), png(tmp_path, "b")]})
    body = resp.get_json()
    assert resp.status_code == 201, body
    assert started == []  # nothing to plan
    assert body["method"] == "clips" and body["title"] == "Hill"
    assert body["clips"] == {"total": 2, "ready": 0, "to_make": 2, "out_of_date": 0, "failed": 0}
    assert [s["state"] for s in body["plan"]["segments"]] == ["not_made", "not_made"]
    assert "take_prompt" not in body["plan"] and "motion_whole" not in body["plan"]
    assert body["disk_bytes"] > 0


def test_view_counts_clips_and_serves_versions(client, takes, tmp_path, renders):
    take = pictures_take(tmp_path, 3)
    long_shot.run_clips(take["id"])
    long_shot.run_clips(take["id"], redo=1)
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "motion": "he waves"}]})
    body = client.get(f"/api/long-shot/{take['id']}").get_json()
    assert body["clips"] == {"total": 3, "ready": 2, "to_make": 0, "out_of_date": 1, "failed": 0}
    seg = body["plan"]["segments"][1]
    assert seg["url"].startswith(f"/api/long-shot/{take['id']}/file/segments/")
    assert seg["versions"][0]["url"].startswith(f"/api/long-shot/{take['id']}/file/segments/")
    assert "made_from" not in seg and "made_from" not in seg["versions"][0]  # machine paths stay here
    assert "clip_estimate" in body and "to_make_estimate_s" in body


def test_an_older_take_is_called_smooth(client, takes):
    p = long_shot.create("a walk", 20, settings={"engine": "single_pass"})
    body = client.get(f"/api/long-shot/{p['id']}").get_json()
    assert body["method"] == "smooth" and "clips" not in body


def test_limits_say_a_take_has_no_upper_length(client, takes, monkeypatch):
    monkeypatch.setattr(long_shot, "keyframe_choices", lambda: {"models": [], "cast": []})
    limits = client.get("/api/long-shot").get_json()["limits"]
    assert limits["take_max_s"] is None and limits["planner_max_s"] == limits["max_s"] == 60.0


def test_copy_as_smooth_leaves_the_clip_take_alone(takes, tmp_path):
    from backend.services import long_take_timeline
    take = all_made(tmp_path, 3)
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "motion": "he waves"}, {"index": 2, "motion": "it ends"}]})
    before = long_shot.load(take["id"])
    copy = long_take_timeline.fork(take["id"], {"mode": "smooth"})
    assert copy["id"] != take["id"] and copy["settings"]["engine"] == "single_pass"
    assert len(copy["plan"]["keyframes"]) == 3 and len(copy["plan"]["segments"]) == 2
    assert [s["motion"] for s in copy["plan"]["segments"]] == ["he waves", ""]
    assert all(s["status"] == "pending" and not s.get("path") for s in copy["plan"]["segments"])
    assert all(copy["id"] in k["path"] and Path(k["path"]).is_file() for k in copy["plan"]["keyframes"])
    assert copy["duration_s"] == 10.0 and copy["status"] == "keyframes_ready"
    assert long_shot.load(take["id"]) == before


def test_copy_as_smooth_says_when_the_take_is_too_long(takes, tmp_path):
    from backend.services import long_take_timeline
    take = pictures_take(tmp_path, 14)
    with pytest.raises(long_shot.LongShotError, match="60"):
        long_take_timeline.fork(take["id"], {"mode": "smooth"})


def test_copy_as_clip_by_clip_from_an_older_take(takes, tmp_path):
    from backend.services import long_take_timeline
    old = long_shot.create("a walk", 20, settings={"engine": "single_pass", "post_rife": False})
    keys = [dict(index=i, t=i * 5.0, frame=f"k{i}", source="render", status="done", error=None,
                 path=png(long_shot.project_dir(old["id"]) / "keyframes", f"k{i}")) for i in range(5)]
    old.update(status="done", plan=dict(move="other", look="clay", camera="a track", keyframes=keys, segments=[
        dict(index=i, motion=f"note {i}", status="done", path=None, frames=44) for i in range(4)]))
    long_shot.save(old)
    copy = long_take_timeline.fork(old["id"], {"mode": "clips"})
    # The switch for smoothing is on clip-by-clip takes only: what the smooth one held was never chosen.
    assert copy["settings"]["post_rife"] is True
    assert copy["settings"]["engine"] == "clips" and copy["duration_s"] == 25.0
    assert [s["motion"] for s in copy["plan"]["segments"]] == ["note 0", "note 1", "note 2", "note 3", ""]
    assert all("frames" not in s for s in copy["plan"]["segments"])
    assert [long_shot.clip_state(copy, i) for i in range(5)] == ["not_made"] * 5
    assert copy["plan"]["look"] == "clay" and long_shot.load(old["id"])["plan"]["segments"][0]["frames"] == 44


def test_back_to_five_seconds_each(takes, tmp_path):
    old = long_shot.create("a walk", 20, settings={"engine": "single_pass"})
    keys = [dict(index=i, t=i * 2.75, frame=f"k{i}", source="file", status="done", error=None,
                 path=png(long_shot.project_dir(old["id"]) / "keyframes", f"k{i}")) for i in range(5)]
    old.update(status="keyframes_ready", plan=dict(move="other", look="", camera="c", keyframes=keys, segments=[
        dict(index=i, motion="", status="pending", path=None, frames=44) for i in range(4)]))
    long_shot.save(old)
    from backend.services import long_take_timeline
    long_take_timeline.apply_time(old)
    long_shot.save(old)
    assert long_shot.load(old["id"])["duration_s"] < 20
    p = long_shot.update_plan(old["id"], {"reset_lengths": True})
    assert p["duration_s"] == 20.0 and all("frames" not in s for s in p["plan"]["segments"])
    assert [k["t"] for k in p["plan"]["keyframes"]] == [0.0, 5.0, 10.0, 15.0, 20.0]


# ── the chat tool ────────────────────────────────────────────────────────

def test_the_chat_tool_describes_pictures_and_clips(takes, tmp_path):
    from backend.tools import long_take_tools
    take = pictures_take(tmp_path, 5)
    made(take, 0)
    made(take, 1)
    long_shot.update_plan(take["id"], {"segments": [{"index": 2, "motion": "she turns"}]})
    text = long_take_tools.describe(long_take_tools.LongTakeStepTool(), long_shot.load(take["id"]))
    assert "5 pictures" in text and "25 seconds" in text and "2 of 5 clips ready" in text
    assert "3 [not made] she turns" in text
    assert "single" not in text.lower() and "keyframe" not in text.lower()
    assert 'action="render"' in text and "makes the 3 clips" in text


def test_the_chat_tool_renders_a_clip_take_as_clips(takes, tmp_path, monkeypatch):
    from backend.tools import long_take_tools
    take = pictures_take(tmp_path, 2)
    long_shot.edit_keyframes(take["id"], insert={"at": 2, "frame": "a red barn at dusk"})  # not drawn yet
    started = []
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: started.append(a) or "task-1")
    tool = long_take_tools.LongTakeStepTool()
    monkeypatch.setattr(long_take_tools, "is_mcp_transport", lambda t: False)
    result = tool.execute(take_id=take["id"], action="render")
    assert result.success, result.error
    assert started == [(take["id"], "segments", "long_shot.clips", take["id"], None, None)]


def test_the_chat_tool_no_longer_promises_a_single_pass():
    from backend.tools import long_take_tools
    text = long_take_tools.LongTakeTool.description
    assert "single pass" not in text and "adding pictures" in text


# ── the notes wand on a clip-by-clip take ────────────────────────────────

def test_the_wand_writes_the_notes_between_pictures_and_leaves_the_ending(take3, monkeypatch):
    from backend.services import long_take_wand
    seen = {}

    def write_notes(plan, **kw):
        seen["rows"] = (len(plan["keyframes"]), len(plan["segments"]))
        return {"notes": ["one to two", "two to three"], "seen": {}, "pictures_read": 3, "status": "ok", "method": "m"}
    monkeypatch.setattr(long_take_wand, "write_notes", write_notes)
    long_shot.update_plan(take3["id"], {"segments": [{"index": 2, "motion": "it ends"}]})
    p = long_shot.write_notes(take3["id"])
    assert seen["rows"] == (3, 2)  # the wand is given the pairs of pictures
    assert [s["motion"] for s in p["plan"]["segments"]] == ["one to two", "two to three", "it ends"]


def test_the_wand_writes_an_empty_ending_and_is_given_it_apart(take3, monkeypatch):
    from backend.services import long_take_wand
    seen = {}

    def write_notes(plan, **kw):
        seen["ending"] = kw.get("ending")
        return {"notes": ["one to two", "two to three", "it carries on"], "seen": {}, "pictures_read": 3,
                "status": "ok", "method": "m"}
    monkeypatch.setattr(long_take_wand, "write_notes", write_notes)
    p = long_shot.write_notes(take3["id"])
    assert seen["ending"]["seconds"] > 0 and not seen["ending"]["motion"]
    assert [s["motion"] for s in p["plan"]["segments"]] == ["one to two", "two to three", "it carries on"]
    # An ending note that is there stays, whoever wrote it.
    long_shot.write_notes(take3["id"])
    assert long_shot.load(take3["id"])["plan"]["segments"][2]["motion"] == "it carries on"


def test_the_wand_suggests_a_note_for_the_ending(take3, monkeypatch):
    from backend.services import long_take_wand
    monkeypatch.setattr(long_take_wand, "write_notes", lambda plan, **kw: {
        "notes": ["a", "b", "the walk carries on"], "seen": {}, "pictures_read": 3, "status": "ok", "method": "m"})
    assert long_shot.suggest_note(take3["id"], 2)["note"] == "the walk carries on"


# ── hand-over to the Video Editor ────────────────────────────────────────

class FakeStore:
    def __init__(self):
        self.made = []

    def create(self, name, editable=None):
        self.made.append((name, editable))
        return {"id": "proj1", "name": name}


def fake_register(seen):
    def register(path, name, folder):
        seen.append((path, name, folder))
        return {"id": 100 + len(seen), "filename": name}
    return register


def test_open_in_video_editor_puts_the_ready_clips_in_a_project(takes, tmp_path):
    take = pictures_take(tmp_path, 3, title="Hill")
    made(take, 0)
    made(take, 1)
    before = long_shot.load(take["id"])
    store, seen = FakeStore(), []
    out = long_shot.editor_project(take["id"], store=store, register=fake_register(seen))
    assert out == {"project_id": "proj1", "name": "Hill", "clips": 2}
    name, editable = store.made[0]
    assert name == "Hill"
    assert [(c["documentId"], c["clipId"], c["filename"], c["kind"]) for c in editable["timeline"]["bin"]] == [
        (101, "doc101", "Hill clip 01.mp4", "video"), (102, "doc102", "Hill clip 02.mp4", "video")]
    assert [s[0] for s in seen] == [seg["path"] for seg in before["plan"]["segments"][:2]]
    assert long_shot.load(take["id"]) == before  # the take is not changed


def test_open_in_video_editor_needs_a_clip(take3):
    with pytest.raises(long_shot.LongShotError, match="first clip"):
        long_shot.editor_project(take3["id"], store=FakeStore(), register=fake_register([]))


def test_a_clip_the_library_refuses_is_reported(takes, tmp_path):
    take = pictures_take(tmp_path, 1)
    made(take, 0)
    with pytest.raises(long_shot.LongShotError, match="library"):
        long_shot.editor_project(take["id"], store=FakeStore(), register=lambda *a: None)


def test_a_takes_ready_clips_become_library_files_without_a_project(takes, tmp_path):
    take = pictures_take(tmp_path, 3, title="Hill")
    made(take, 0)
    made(take, 1)
    before = long_shot.load(take["id"])
    seen = []
    docs = long_shot.library_clips(take["id"], register=fake_register(seen))
    assert docs == [{"id": 101, "filename": "Hill clip 01.mp4"}, {"id": 102, "filename": "Hill clip 02.mp4"}]
    assert [s[0] for s in seen] == [seg["path"] for seg in before["plan"]["segments"][:2]]
    assert long_shot.load(take["id"]) == before  # the take is not changed


def test_one_clip_is_filed_alone_wherever_it_stands(takes, tmp_path):
    take = pictures_take(tmp_path, 3, title="Hill")
    p = made(take, 2)
    seen, rows = [], p["plan"]["segments"]
    assert long_shot.library_clips(take["id"], register=fake_register(seen)) == []  # the row stops at clip 1
    docs = long_shot.library_clips(take["id"], clip=rows[2]["id"], register=fake_register(seen))
    assert docs == [{"id": 101, "filename": "Hill clip 03.mp4"}] and seen[0][0] == rows[2]["path"]
    with pytest.raises(long_shot.LongShotError, match="not ready"):
        long_shot.library_clips(take["id"], clip=rows[0]["id"], register=fake_register(seen))


def test_library_files_are_traced_to_the_takes_clips(take3, renders):
    first = long_shot.run_clips(take3["id"])["plan"]["segments"]
    now = long_shot.run_clips(take3["id"], redo=1)["plan"]["segments"]
    files = {1: first[0]["path"], 2: first[1]["path"], 3: now[1]["path"], 4: "/elsewhere/other.mp4", 5: None}
    found = long_shot.clips_among(take3["id"], list(files), file_of=files.get)
    assert found == [{"id": 1, "clip": now[0]["id"], "current": True}, {"id": 2, "clip": now[1]["id"], "current": False},
                     {"id": 3, "clip": now[1]["id"], "current": True}]


def test_a_take_with_no_clip_made_has_no_library_clips(take3):
    assert long_shot.library_clips(take3["id"], register=fake_register([])) == []


# ── pictures that share little, and a picture painted between ────────────

def textured(folder, name, seed, shift=0, size=(640, 368)):
    """A picture with enough detail to match: random blocks, optionally slid left by ``shift`` pixels."""
    import numpy as np
    rng = np.random.default_rng(seed)
    wide = rng.integers(0, 255, (size[1] // 8, (size[0] * 2) // 8, 3), dtype=np.uint8)
    img = Image.fromarray(wide).resize((size[0] * 2, size[1]), Image.NEAREST).crop((shift, 0, shift + size[0], size[1]))
    path = Path(folder) / f"{name}.png"
    img.save(path)
    return str(path)


def test_pictures_that_overlap_share_and_unrelated_ones_do_not(tmp_path):
    a = textured(tmp_path, "a", seed=1)
    half_on = textured(tmp_path, "b", seed=1, shift=320)
    other = textured(tmp_path, "c", seed=2)
    assert long_shot.pair_shares(a, half_on) > long_shot.SHARE_MIN_INLIERS
    assert long_shot.pair_shares(a, other) < long_shot.SHARE_MIN_INLIERS


def test_a_picture_too_plain_to_match_is_not_judged(tmp_path):
    assert long_shot.pair_shares(png(tmp_path, "flat1"), png(tmp_path, "flat2")) is None


def test_the_view_marks_a_pair_that_shares_little(client, takes, tmp_path):
    p = long_shot.create(title="Hill", pictures=[textured(tmp_path, "a", 1), textured(tmp_path, "b", 1, shift=320),
                                                 textured(tmp_path, "c", 2)])
    segs = client.get(f"/api/long-shot/{p['id']}").get_json()["plan"]["segments"]
    assert [s["shares_little"] for s in segs] == [False, True, False]  # the last clip has no second picture


def test_meet_canvas_puts_half_of_each_side_by_side(tmp_path):
    import numpy as np
    a, b = textured(tmp_path, "a", 1), textured(tmp_path, "b", 2)
    canvas, mask = long_shot.meet_canvas(a, b, (640, 368), (1, 0))
    assert canvas.size == (640, 368) and mask.size == (640, 368)
    A, B, C, M = (np.asarray(x) for x in (Image.open(a).convert("RGB"), Image.open(b).convert("RGB"), canvas, mask))
    # Travelling right: what was on A's right is now on the left, and B's left edge is on the right.
    assert (C[:, :80] == A[:, 320:400]).all() and (C[:, 560:] == B[:, 240:320]).all()
    assert M[:, :80].max() == 0 and M[:, 560:].max() == 0 and M[:, 320].min() == 255


def test_meet_canvas_follows_the_camera_the_other_way(tmp_path):
    import numpy as np
    a, b = textured(tmp_path, "a", 1), textured(tmp_path, "b", 2)
    canvas, _ = long_shot.meet_canvas(a, b, (640, 368), (-1, 0))
    A, B, C = (np.asarray(x) for x in (Image.open(a).convert("RGB"), Image.open(b).convert("RGB"), canvas))
    assert (C[:, 560:] == A[:, 240:320]).all() and (C[:, :80] == B[:, 320:400]).all()


def painted(monkeypatch):
    calls = []

    def paint(canvas, mask, prompt, out, seed, size, work, loras=None):
        calls.append({"prompt": prompt, "size": size, "loras": loras})
        canvas.save(out)
        return out
    monkeypatch.setattr(long_shot, "_paint", paint)
    return calls


def test_a_picture_painted_between_waits_to_be_approved(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    long_shot.update_plan(take["id"], {"look": "clay"})
    calls = painted(monkeypatch)
    p = long_shot.run_between(take["id"], 1, "right")
    assert p["status"] != "running" and not p.get("error")
    assert len(p["plan"]["keyframes"]) == 3  # nothing is added until the person says so
    prop = p["plan"]["proposals"][0]
    assert prop["after"] == p["plan"]["keyframes"][1]["id"] and Path(prop["path"]).is_file()
    assert "clay" in calls[0]["prompt"]


def test_using_the_painted_picture_adds_it_and_touches_one_clip(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    painted(monkeypatch)
    prop = long_shot.run_between(take["id"], 0, "right")["plan"]["proposals"][0]
    p = long_shot.settle_between(take["id"], prop["id"], True)
    assert len(p["plan"]["keyframes"]) == 4 and p["duration_s"] == 20.0 and p["plan"]["proposals"] == []
    assert p["plan"]["keyframes"][1]["source"] == "file"
    assert states(p) == ["out_of_date", "not_made", "ready", "ready"]


def test_discarding_the_painted_picture_changes_nothing_else(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    painted(monkeypatch)
    before = long_shot.load(take["id"])["plan"]
    prop = long_shot.run_between(take["id"], 0, "right")["plan"]["proposals"][0]
    p = long_shot.settle_between(take["id"], prop["id"], False)
    assert p["plan"]["proposals"] == [] and Path(prop["path"]).is_file()
    assert {k: v for k, v in p["plan"].items() if k != "proposals"} == before


# ── the take's image LoRAs on edited, painted and redrawn pictures ───────

def editor(monkeypatch, installed=True):
    """The image editor replaced by one that copies the picture and records what it was asked."""
    import shutil
    from backend.services import comfyui_image_generator as comfy
    calls = []

    def edit(self, *, image_path, instruction, output_path, loras=None, **_):
        calls.append({"instruction": instruction, "loras": loras, "image": image_path})
        shutil.copyfile(image_path, output_path)
        return output_path
    monkeypatch.setattr(comfy.ComfyUIImageGenerator, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(comfy.ComfyUIImageGenerator, "moss_edit_installed", lambda self: installed)
    monkeypatch.setattr(comfy.ComfyUIImageGenerator, "edit_image_moss", edit)
    return calls


def with_lora(monkeypatch, take):
    """One MOSS-Image LoRA with a trigger word on the take's settings, as the LoRA helper would resolve it."""
    from backend.services import image_lora_choices as choices
    lora = [{"path": "/loras/clay.safetensors", "strength": 0.8}]
    monkeypatch.setattr(choices, "resolved", lambda picks, family: (lora if family == "moss-image" and picks else [], None))
    monkeypatch.setattr(choices, "with_trigger_words", lambda text, picks, family: f"claystyle, {text}")
    monkeypatch.setattr(choices, "for_family", lambda picks, family: list(picks) if family == "moss-image" else [])
    p = long_shot.load(take["id"])
    p["settings"]["image_loras"] = [{"id": "clay", "strength": 0.8}]
    long_shot.save(p)
    return lora


def test_a_picture_painted_between_loads_the_takes_loras(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    lora = with_lora(monkeypatch, take)
    calls = painted(monkeypatch)
    long_shot.run_between(take["id"], 0, "right")
    assert calls[0]["loras"] == lora and calls[0]["prompt"].startswith("claystyle, ")


def test_a_picture_painted_between_without_loras_is_painted_as_before(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    calls = painted(monkeypatch)
    long_shot.run_between(take["id"], 0, "right")
    assert calls[0]["loras"] == [] and calls[0]["prompt"].startswith("One continuous place")


def test_a_picture_made_from_the_one_before_loads_the_takes_loras(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 2)
    lora = with_lora(monkeypatch, take)
    calls = editor(monkeypatch)
    p = long_shot.load(take["id"])
    key = {**p["plan"]["keyframes"][1], "source": "edit", "change": "she waves"}
    out = str(tmp_path / "edited.png")
    monkeypatch.setattr(long_shot, "_owns", lambda take: True)
    long_shot._edit_still(p, p["plan"]["keyframes"][0]["path"], key, p["plan"], out, 7)
    assert calls[0]["loras"] == lora
    assert calls[0]["instruction"].startswith("claystyle, ") and "she waves" in calls[0]["instruction"]


def test_which_loras_reach_the_editor_is_told(client, takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 2)
    assert client.get(f"/api/long-shot/{take['id']}").get_json()["editor_image_loras"] == []
    with_lora(monkeypatch, take)
    assert client.get(f"/api/long-shot/{take['id']}").get_json()["editor_image_loras"] == ["clay"]


def test_a_redrawn_picture_waits_to_be_approved(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    long_shot.update_plan(take["id"], {"look": "clay"})
    lora = with_lora(monkeypatch, take)
    calls = editor(monkeypatch)
    before = [k["path"] for k in long_shot.load(take["id"])["plan"]["keyframes"]]
    p = long_shot.run_restyle(take["id"], 1)
    assert p["status"] != "running" and not p.get("error")
    assert [k["path"] for k in p["plan"]["keyframes"]] == before  # nothing is replaced until the person says so
    prop = p["plan"]["proposals"][0]
    assert prop["kind"] == "restyle" and prop["replaces"] == p["plan"]["keyframes"][1]["id"] and Path(prop["path"]).is_file()
    assert calls[0]["image"] == before[1] and calls[0]["loras"] == lora
    assert "Add nothing and remove nothing" in calls[0]["instruction"]
    assert calls[0]["instruction"].endswith("to: claystyle, clay.")  # the trigger word sits inside the style


def test_using_the_redrawn_picture_replaces_its_own_and_touches_two_clips(client, takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    long_shot.update_plan(take["id"], {"look": "clay"})
    for i in range(3):
        made(long_shot.load(take["id"]), i)
    editor(monkeypatch)
    prop = long_shot.run_restyle(take["id"], 1)["plan"]["proposals"][0]
    shown = client.get(f"/api/long-shot/{take['id']}").get_json()["plan"]["proposals"][0]
    assert (shown["kind"], shown["after_index"]) == ("restyle", 1)
    old = long_shot.load(take["id"])["plan"]["keyframes"][1]["path"]
    p = long_shot.settle_between(take["id"], prop["id"], True)
    assert len(p["plan"]["keyframes"]) == 3 and p["plan"]["proposals"] == []
    assert p["plan"]["keyframes"][1]["path"] != old and p["plan"]["keyframes"][1]["source"] == "file"
    assert states(p) == ["out_of_date", "out_of_date", "ready"]


def test_discarding_the_redrawn_picture_keeps_the_picture(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 2)
    long_shot.update_plan(take["id"], {"look": "clay"})
    editor(monkeypatch)
    before = long_shot.load(take["id"])["plan"]["keyframes"]
    prop = long_shot.run_restyle(take["id"], 0)["plan"]["proposals"][0]
    p = long_shot.settle_between(take["id"], prop["id"], False)
    assert p["plan"]["proposals"] == [] and p["plan"]["keyframes"] == before


def test_a_take_with_no_look_and_no_lora_has_no_style_to_redraw_in(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 2)
    calls = editor(monkeypatch)
    p = long_shot.run_restyle(take["id"], 0)
    assert p["status"] == "failed" and "Set a look" in p["error"] and calls == []


def test_restyle_route(client, take3, monkeypatch):
    started = []
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: started.append(a) or "task-1")
    resp = client.post(f"/api/long-shot/{take3['id']}/keyframes/1/restyle", json={})
    assert resp.status_code == 202 and started[0][1:] == ("keyframes", "long_shot.restyle", take3["id"], 1)


def test_no_picture_is_painted_after_the_last_one(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 2)
    painted(monkeypatch)
    p = long_shot.run_between(take["id"], 1, "right")
    assert p["status"] == "failed" and "two pictures" in p["error"]


def test_between_routes(client, take3, monkeypatch):
    started = []
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: started.append(a) or "task-1")
    resp = client.post(f"/api/long-shot/{take3['id']}/between", json={"index": 0, "direction": "left"})
    assert resp.status_code == 202
    assert started == [(take3["id"], "keyframes", "long_shot.between", take3["id"], 0, "left")]
    bad = client.post(f"/api/long-shot/{take3['id']}/between", json={"index": 0, "direction": "sideways"})
    assert bad.status_code == 400


# ── joins where the picture nearly stands still ──────────────────────────

def _measured(join_change):
    """A take that moves (change 8) and then nearly stands still (0.6), with a join in the still part."""
    change = [8.0] * 40 + [0.6] * 10 + [join_change] + [0.6] * 10
    return {"change": change, "flow": [(0.0, 0.0)] * len(change), "brightness": [50.0] * (len(change) + 1)}, 51


def test_a_join_in_still_footage_is_not_flagged_for_ordinary_change():
    t, seam = _measured(3.9)
    plain = long_shot._seam_row(t, seam, long_shot.SEAM_WINDOW)
    assert plain["ratio"] == 6.5 and plain["flagged"] is True  # against its still surroundings alone
    row = long_shot._seam_row(t, seam, long_shot.SEAM_WINDOW, floor=long_shot._still_floor(t))
    assert row["ratio"] == 6.5 and row["flagged"] is False  # no more change than the take's own motion


def test_a_real_jump_in_still_footage_is_still_flagged():
    t, seam = _measured(30.0)
    assert long_shot._seam_row(t, seam, long_shot.SEAM_WINDOW, floor=long_shot._still_floor(t))["flagged"] is True


@needs_ffmpeg
def test_finish_measures_joins_with_the_still_floor(takes, tmp_path, monkeypatch):
    take = real_take(tmp_path, 2, [0, 1])
    asked = {}
    real = long_shot.continuity_report

    def report(video, seams, **kw):
        asked.update(kw)
        return real(video, seams, **kw)
    monkeypatch.setattr(long_shot, "continuity_report", report)
    long_shot.finish_clips(take["id"])
    assert asked.get("still_floor") is True


def test_one_clip_has_a_measured_estimate():
    from backend.services.video_model_registry import model_capabilities
    points = model_capabilities(long_shot.SEGMENT_MODEL)["long_take"]["measured_more"]
    assert any(m["frames"] == 81 and (m["width"], m["height"]) == (832, 480) for m in points)


# ── found by the whole-branch review ─────────────────────────────────────

def test_a_take_made_straight_through_gets_its_clips(takes, renders, monkeypatch):
    _planner(monkeypatch)

    def still(p, prompt, out, seed):
        Image.new("RGB", (64, 64), (200, 30, 30)).save(out)
        return out
    monkeypatch.setattr(long_shot, "_render_still", still)
    p = long_shot.run_all(long_shot.create("a walk", 10)["id"])
    assert p["status"] != "failed", p.get("error")
    assert len(renders) == 2 and states(long_shot.load(p["id"])) == ["ready", "ready"]


def test_undo_keeps_the_clips_made_since(take3, renders):
    long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "motion": "he waves"}]})
    made_paths = [s["path"] for s in long_shot.run_clips(take3["id"])["plan"]["segments"]]
    from backend.services import long_take_history
    p = long_take_history.change(take3["id"], "undo")
    segs = p["plan"]["segments"]
    assert segs[0]["motion"] == ""  # the note is undone
    assert [s["path"] for s in segs] == made_paths  # the clips are still the take's
    assert states(p) == ["out_of_date", "ready", "ready"]


def test_a_redo_that_fails_leaves_the_clip_it_had_ready(take3, renders):
    long_shot.run_clips(take3["id"])
    before = long_shot.load(take3["id"])["plan"]["segments"][1]
    renders.fail_on(4)
    p = long_shot.run_clips(take3["id"], redo=1)
    seg = p["plan"]["segments"][1]
    assert long_shot.clip_state(p, 1) == "ready" and seg["path"] == before["path"] and seg.get("seed") == before.get("seed")
    assert "Clip 2" in p["error"]


def test_a_redo_that_is_stopped_leaves_the_clip_it_had_ready(take3, renders):
    long_shot.run_clips(take3["id"])
    renders.on_call(4, lambda: long_shot.stop(take3["id"]))
    long_shot.run_clips(take3["id"], redo=1)
    assert states(long_shot.load(take3["id"])) == ["ready"] * 3


def test_deleting_a_picture_and_undoing_brings_every_clip_back(takes, tmp_path):
    from backend.services import long_take_history
    take = all_made(tmp_path, 4)
    long_shot.edit_keyframes(take["id"], delete=2)
    p = long_take_history.change(take["id"], "undo")
    assert states(p) == ["ready"] * 4


def test_installing_a_faster_profile_does_not_send_clips_back(take3, monkeypatch):
    monkeypatch.setattr(long_shot, "_speed_profile", lambda model, wanted: None)  # its LoRAs are not installed
    made(take3, 0)
    monkeypatch.setattr(long_shot, "_speed_profile", lambda model, wanted: wanted)  # now they are
    assert long_shot.clip_state(long_shot.load(take3["id"]), 0) == "ready"


def test_a_stitch_that_finds_nothing_to_do_does_not_stay_running(take3):
    p = long_shot.load(take3["id"])
    p["finish"] = {"status": "running"}
    long_shot.save(p)
    with pytest.raises(long_shot.LongShotError):
        long_shot.finish_clips(take3["id"])
    assert long_shot.load(take3["id"])["finish"]["status"] == "failed"


def test_a_stage_that_ends_keeps_a_stitch_made_meanwhile(take3):
    held = long_shot.mark_running(take3["id"], "keyframes")  # the copy a stage works on
    disk = long_shot.load(take3["id"])
    disk.update(finish={"status": "done", "clips": 1, "of": 3, "paths": []}, final_path="/x/stitched.mp4")
    long_shot.save(disk)
    long_shot._end(held, status="keyframes_ready")
    now = long_shot.load(take3["id"])
    assert now["finish"]["status"] == "done" and now["final_path"] == "/x/stitched.mp4"


def test_a_queued_render_of_an_older_take_keeps_its_method_and_length(takes, monkeypatch):
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: "task-1")
    p = long_shot.create("a valley", 12, settings={"engine": "single_pass"})
    keys = [dict(index=i, t=i * 5.0, frame=f"k{i}", source="file", status="done", error=None,
                 path=png(long_shot.project_dir(p["id"]) / "keyframes", f"k{i}")) for i in range(p["layout"]["keyframes"])]
    p.update(status="keyframes_ready", plan=dict(move="other", look="", camera="c", keyframes=keys, segments=[
        dict(index=i, motion="pan", status="pending", path=None) for i in range(p["layout"]["segments"])]))
    long_shot.save(p)
    parent = long_shot.queue_render(p["id"])
    child = long_shot.load(parent["queue"][0]["id"])
    assert child["settings"]["engine"] == "single_pass" and child["duration_s"] == 12.0


def test_the_old_join_stage_is_refused_on_a_clip_take(take3):
    p = long_shot.run_join(take3["id"])
    assert p["status"] == "failed" and "Finish" in p["error"]


def test_a_row_edit_can_be_asked_first(takes, tmp_path):
    take = all_made(tmp_path, 5)
    before = long_shot.load(take["id"])
    out = long_shot.edit_keyframes(take["id"], order=[0, 2, 1, 3, 4], dry_run=True)
    assert out == {"clips_to_remake": [0, 1, 2], "clips_kept": [3, 4], "pictures_to_remake": []}
    gone = long_shot.edit_keyframes(take["id"], delete=4, dry_run=True)
    assert gone["clips_to_remake"] == [3]  # the clip that landed on it now runs free
    assert long_shot.load(take["id"]) == before and Path(before["plan"]["keyframes"][4]["path"]).is_file()


def test_changing_a_picture_does_not_send_built_pictures_back(takes, tmp_path):
    take = all_made(tmp_path, 4)
    p = long_shot.load(take["id"])
    p["plan"]["move"] = "pan_right"
    for k in p["plan"]["keyframes"][1:]:
        k["source"] = "nest"  # a planned pan: each picture built from the one before
    long_shot.save(p)
    p = long_shot.update_plan(take["id"], {"keyframes": [{"index": 0, "path": png(tmp_path, "new")}]})
    assert [k["status"] for k in p["plan"]["keyframes"]] == ["done"] * 4
    assert states(p) == ["out_of_date", "ready", "ready", "ready"]


@needs_ffmpeg
def test_a_longer_stitch_reuses_the_groups_it_already_encoded(tmp_path, monkeypatch):
    clips = [clip(tmp_path, f"c{i}") for i in range(35)]
    cache = tmp_path / "parts"
    long_shot.join_clips(clips[:33], str(tmp_path / "a.mp4"), cache_dir=cache)
    encodes = []
    run = subprocess.run

    def counting(cmd, *a, **kw):
        if cmd[0] == "ffmpeg" and "-filter_complex" in cmd:
            encodes.append(cmd.count("-i"))
        return run(cmd, *a, **kw)
    monkeypatch.setattr(long_shot.subprocess, "run", counting)
    out = long_shot.join_clips(clips, str(tmp_path / "b.mp4"), cache_dir=cache)
    assert encodes == [3]  # only the last group, which grew, is encoded again
    assert out["frames"] == 35 * 9 - 34 == long_shot._probe(str(tmp_path / "b.mp4"))["frames"]
    assert len(list(cache.glob("*.mp4"))) == 3  # groups no stitch uses any more are cleared


@needs_ffmpeg
def test_measuring_only_near_the_joins_reads_the_same_at_the_joins(tmp_path):
    clips = [clip(tmp_path, f"c{i}", frames=33) for i in range(3)]
    out = str(tmp_path / "out.mp4")
    seams = long_shot.join_clips(clips, out)["seams"]
    whole = long_shot.continuity_report(out, seams)
    near = long_shot.continuity_report(out, seams, joins_only=True)
    assert near["rows"] == whole["rows"] and near["frames"] == whole["frames"]


def test_the_chat_tool_announces_a_new_take_as_pictures(takes, monkeypatch):
    from backend.tools import long_take_tools
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: "task-1")
    monkeypatch.setattr(long_take_tools, "is_mcp_transport", lambda t: False)
    result = long_take_tools.LongTakeTool().execute(brief="a walk through the snow", seconds=15)
    assert result.success, result.error
    assert "15 s, 3 pictures" in result.output and "keyframe" not in result.output.lower()


def test_row_edits_can_be_asked_first_over_the_api(client, takes, tmp_path):
    take = all_made(tmp_path, 4)
    before = long_shot.load(take["id"])
    moved = client.post(f"/api/long-shot/{take['id']}/keyframes/reorder", json={"order": [1, 0, 2, 3], "dry_run": True})
    assert moved.get_json() == {"clips_to_remake": [0, 1], "clips_kept": [2, 3], "pictures_to_remake": []}
    gone = client.delete(f"/api/long-shot/{take['id']}/keyframes/3?dry_run=1")
    assert gone.get_json() == {"clips_to_remake": [2], "clips_kept": [0, 1], "pictures_to_remake": []}
    assert long_shot.load(take["id"]) == before


def qwen_editor(monkeypatch, installed=True):
    """Qwen-Image-Edit replaced by one that copies the picture and records what it was asked."""
    import shutil
    from backend.services import comfyui_image_generator as comfy
    calls = []

    def edit(self, *, image_paths, instruction, output_path, loras=None, **_):
        calls.append({"instruction": instruction, "loras": loras, "images": image_paths})
        shutil.copyfile(image_paths[0], output_path)
        return output_path
    monkeypatch.setattr(comfy.ComfyUIImageGenerator, "qwen_edit_installed", lambda self: installed)
    monkeypatch.setattr(comfy.ComfyUIImageGenerator, "edit_image_qwen", edit)
    return calls


def test_a_take_set_to_the_other_editor_makes_its_edited_pictures_there(takes, tmp_path, monkeypatch):
    from backend.services import image_lora_choices as choices
    take = all_made(tmp_path, 2)
    moss, qwen = editor(monkeypatch), qwen_editor(monkeypatch)
    lora = [{"path": "/loras/next.safetensors", "strength": 0.8}]
    monkeypatch.setattr(choices, "resolved", lambda picks, family: (lora if family == "qwen-image-edit" else [], None))
    monkeypatch.setattr(choices, "with_trigger_words", lambda text, picks, family: f"{family}: {text}")
    monkeypatch.setattr(long_shot, "_owns", lambda take: True)
    p = long_shot.update_plan(take["id"], {"settings": {"picture_editor": "qwen-image-edit"}})
    p["settings"]["image_loras"] = [{"id": "next", "strength": 0.8}]
    key = {**p["plan"]["keyframes"][1], "source": "edit", "change": "she waves"}
    long_shot._edit_still(p, p["plan"]["keyframes"][0]["path"], key, p["plan"], str(tmp_path / "edited.png"), 7)
    assert not moss and qwen[0]["loras"] == lora and qwen[0]["images"] == [p["plan"]["keyframes"][0]["path"]]
    assert qwen[0]["instruction"].startswith("qwen-image-edit: ") and "she waves" in qwen[0]["instruction"]


def test_an_editor_that_is_unknown_or_not_installed_is_refused(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 2)
    editor(monkeypatch)
    qwen_editor(monkeypatch, installed=False)
    for name, words in (("qwen-image-edit", "not installed"), ("paintbrush", "picture_editor is one of")):
        with pytest.raises(long_shot.LongShotError, match=words):
            long_shot.update_plan(take["id"], {"settings": {"picture_editor": name}})
    assert long_shot.picture_editor(long_shot.load(take["id"])["settings"]) == "moss-image-edit"


def test_changing_the_editor_sends_back_pictures_made_from_the_one_before(takes, tmp_path, monkeypatch):
    take = all_made(tmp_path, 3)
    editor(monkeypatch)
    qwen_editor(monkeypatch)
    p = long_shot.load(take["id"])
    p["plan"]["keyframes"][1].update(source="edit", change="she waves")
    long_shot.save(p)
    p = long_shot.update_plan(take["id"], {"settings": {"picture_editor": "qwen-image-edit"}})
    assert [k["status"] for k in p["plan"]["keyframes"]] == ["done", "stale", "done"]
    assert p["settings"]["picture_editor"] == "qwen-image-edit"


def test_the_page_is_told_which_editors_a_take_can_use(client, takes, monkeypatch):
    editor(monkeypatch)
    qwen_editor(monkeypatch, installed=False)
    rows = client.get("/api/long-shot").get_json()["edit"]["editors"]
    assert [(r["id"], r["installed"], r["lora_family"]["id"]) for r in rows] == [
        ("moss-image-edit", True, "moss-image"), ("qwen-image-edit", False, "qwen-image-edit")]


def trigger_words(monkeypatch, words):
    from types import SimpleNamespace
    from backend.services import image_lora_choices as choices
    monkeypatch.setattr(choices, "_generator", lambda: SimpleNamespace(user_entries={"next": {"trigger_words": words}}))
    monkeypatch.setattr(choices, "for_family", lambda picks, family: picks)
    return lambda text: choices.with_trigger_words(text, [{"id": "next"}], "qwen-image-edit")


def test_a_trigger_that_ends_in_a_colon_opens_the_instruction(monkeypatch):
    put = trigger_words(monkeypatch, ["Next Scene:"])
    assert put("Keep the camp as it is. She waves.") == "Next Scene: Keep the camp as it is. She waves."
    assert put("Keep the camp as it is. next scene: She waves.") == "Next Scene: Keep the camp as it is. She waves."
    assert put("Next Scene: She waves.") == "Next Scene: She waves."


def test_an_opening_trigger_goes_ahead_of_the_plain_trigger_words(monkeypatch):
    put = trigger_words(monkeypatch, ["claystyle", "Next Scene:"])
    assert put("She waves.") == "Next Scene: claystyle, She waves."
    assert put("She waves, claystyle.") == "Next Scene: She waves, claystyle."


# ── the same character from clip to clip ─────────────────────────────────

@pytest.fixture()
def faces(monkeypatch):
    """Face readings by file: ``faces[path]`` is the score of every frame, 0.9 where none is set."""
    from backend.services import likeness_score
    scores = {}

    def score_over(references, items, **limits):
        rows = [{"frames": [{"frame": 0, "score": scores.get(i["path"], 0.9), "turn": 0.05, "box": [0, 0, 100, 130]}]}
                for i in items]
        return {"references": 1, "items": rows}

    monkeypatch.setattr(long_shot, "face_check_problem", lambda settings=None: None)
    monkeypatch.setattr(likeness_score, "score_over", score_over)
    return scores


def test_every_clip_is_told_who_the_first_picture_shows(take3, renders, monkeypatch):
    monkeypatch.setattr(long_shot, "describe_character", lambda path: "the woman in a green cloak")
    p = long_shot.run_clips(take3["id"])
    assert p["plan"]["who"] == "the woman in a green cloak"
    assert all(c["prompt"].startswith("The woman in a green cloak. ") for c in renders)
    calls = len(renders)
    long_shot.run_clips(take3["id"])
    assert len(renders) == calls  # the words were there before the first clip, so none is out of date


def test_another_opening_picture_is_looked_at_again(take3, renders, tmp_path, monkeypatch):
    said = {}
    monkeypatch.setattr(long_shot, "describe_character",
                        lambda path: said.setdefault(Path(path).read_bytes(), f"the person number {len(said) + 1}"))
    pid = take3["id"]
    long_shot.run_clips(pid)
    new = tmp_path / "someone_else.png"
    Image.new("RGB", (64, 64), (9, 200, 90)).save(new)
    renders.clear()
    long_shot.update_plan(pid, {"keyframes": [{"index": 0, "path": str(new)}]})
    p = long_shot.run_clips(pid)
    assert p["plan"]["who"] == "the person number 2"
    # Every clip said the first one's words, so every clip is made again.
    assert len(renders) == 3 and all(c["prompt"].startswith("The person number 2. ") for c in renders)

    # Words typed by hand are the person's: another picture leaves them.
    long_shot.update_plan(pid, {"who": "the tall man in a red coat"})
    Image.new("RGB", (64, 64), (200, 9, 90)).save(new)
    long_shot.update_plan(pid, {"keyframes": [{"index": 0, "path": str(new)}]})
    p = long_shot.run_clips(pid)
    assert p["plan"]["who"] == "the tall man in a red coat" and len(said) == 2


def test_a_take_made_before_the_words_existed_keeps_its_clips(take3, renders, monkeypatch):
    p = long_shot.load(take3["id"])
    p["plan"].pop("who")
    long_shot.save(p)
    monkeypatch.setattr(long_shot, "describe_character", lambda path: pytest.fail("an older take is not described"))
    long_shot.run_clips(take3["id"])
    assert "who" not in long_shot.load(take3["id"])["plan"]


def test_a_clip_that_loses_the_face_is_made_once_more(take3, renders, faces, monkeypatch):
    made = []
    real = long_shot._render_clip

    def render(**kwargs):
        path = real(**kwargs)
        made.append(path)
        faces[path] = 0.4 if len(made) == 1 else 0.9
        return path

    monkeypatch.setattr(long_shot, "_render_clip", render)
    p = long_shot.run_clips(take3["id"])
    first = p["plan"]["segments"][0]
    assert len(made) == 4  # three clips, the first of them twice
    assert first["path"] == made[1] and [v["path"] for v in first["versions"]] == [made[0]]
    assert long_shot.held_face(first) is True and long_shot.clip_state(p, 0) == "ready"


def test_the_clip_that_kept_the_face_better_stays(take3, renders, faces, monkeypatch):
    made = []
    real = long_shot._render_clip

    def render(**kwargs):
        path = real(**kwargs)
        made.append(path)
        faces[path] = {1: 0.5, 2: 0.3}.get(len(made), 0.9)
        return path

    monkeypatch.setattr(long_shot, "_render_clip", render)
    p = long_shot.run_clips(take3["id"])
    first = p["plan"]["segments"][0]
    assert len(made) == 4 and first["path"] == made[0] and first["versions"][0]["path"] == made[1]
    assert long_shot.held_face(first) is False and long_shot.clip_state(p, 0) == "ready"
    renders.clear()
    long_shot.run_clips(take3["id"])
    assert not renders


def test_a_second_try_that_holds_by_the_cast_photos_is_kept(take3, renders, faces, tmp_path, monkeypatch):
    """The two references have two lines, so the tries are compared by how far each is over its line."""
    from backend.services import likeness_score
    made, real = [], long_shot._render_clip

    def render(**kwargs):
        made.append(real(**kwargs))
        return made[-1]

    def score_over(references, items, **limits):
        photos = references == ["photo"]

        def score(path):
            if made and path == made[0]:
                return 0.1 if photos else 0.66
            if len(made) > 1 and path == made[1]:
                return 0.60 if photos else 0.50
            return 0.9
        return {"references": 1, "items": [{"frames": [
            {"frame": 0, "score": score(i["path"]), "turn": 0, "box": [0, 0, 100, 130]}]} for i in items]}

    monkeypatch.setattr(long_shot, "_render_clip", render)
    monkeypatch.setattr(likeness_score, "score_over", score_over)
    monkeypatch.setattr(long_shot, "_face_references", lambda p: [(0.70, ["opening"]), (0.55, ["photo"])])
    first = long_shot.run_clips(take3["id"])["plan"]["segments"][0]
    assert first["path"] == made[1] and long_shot.held_face(first) is True


def test_the_opening_picture_is_not_also_a_cast_photo(tmp_path, monkeypatch):
    opening, same, other = tmp_path / "opening.png", tmp_path / "ref1.png", tmp_path / "ref2.png"
    opening.write_bytes(b"her"), same.write_bytes(b"her"), other.write_bytes(b"her on another day")
    monkeypatch.setattr(long_shot, "_cast_subjects", lambda ids: ["her"])
    monkeypatch.setattr("backend.services.cast_face_from_photos.reference_photos", lambda s: [str(same), str(other)])
    p = {"settings": {"subject_ids": [1]}, "plan": {"keyframes": [{"status": "done", "path": str(opening)}]}}
    assert long_shot._face_references(p) == [(long_shot.LIKENESS_HOLDS, [str(opening)]),
                                             (long_shot.LIKENESS_PHOTOS, [str(other)])]


@pytest.mark.parametrize("answer, says", [({"references": 0, "items": []}, "first picture shows no face"),
                                          (None, "face reader did not run")])
def test_a_take_says_when_its_faces_were_not_compared(take3, renders, faces, monkeypatch, answer, says):
    from backend.services import likeness_score
    monkeypatch.setattr(likeness_score, "score_over", lambda references, items, **limits: answer)
    p = long_shot.run_clips(take3["id"])
    assert says in p["face_unread"] and not any(s.get("likeness") for s in p["plan"]["segments"])


def test_another_opening_picture_is_looked_at_again_when_the_first_showed_nobody(take3, renders, tmp_path, monkeypatch):
    monkeypatch.setattr(long_shot, "describe_character", lambda path: "")
    assert long_shot.run_clips(take3["id"])["plan"]["who"] == ""
    monkeypatch.setattr(long_shot, "describe_character", lambda path: "the tall man")
    long_shot.update_plan(take3["id"], {"keyframes": [{"index": 0, "path": png(tmp_path, "someone")}]})
    assert long_shot.run_clips(take3["id"])["plan"]["who"] == "the tall man"


def test_a_clip_is_not_made_again_for_a_picture_of_someone_else(take3, renders, faces, monkeypatch):
    faces[take3["plan"]["keyframes"][1]["path"]] = 0.5
    real = long_shot._render_clip

    def render(**kwargs):
        path = real(**kwargs)
        faces[path] = 0.5
        return path

    monkeypatch.setattr(long_shot, "_render_clip", render)
    p = long_shot.run_clips(take3["id"])
    assert [long_shot.held_face(k) for k in p["plan"]["keyframes"]] == [None, False, True]
    assert len(p["plan"]["segments"][0]["versions"]) == 0 and len(p["plan"]["segments"][1]["versions"]) == 0
    assert len(p["plan"]["segments"][2]["versions"]) == 1  # its only picture is hers


def test_the_last_clip_made_again_for_its_face_lands_on_its_own_picture(take3, renders, faces, monkeypatch):
    made = []
    real = long_shot._render_clip

    def render(**kwargs):
        path = real(**kwargs)
        made.append((path, [pin["path"] for pin in kwargs["pinned"]]))
        faces[path] = 0.4 if len(made) == 3 else 0.9
        return path

    monkeypatch.setattr(long_shot, "_render_clip", render)
    p = long_shot.run_clips(take3["id"])
    own = p["plan"]["keyframes"][2]["path"]
    assert [pins for _path, pins in made[2:]] == [[own], [own, own]]
    last = p["plan"]["segments"][2]
    assert last["path"] == made[3][0] and long_shot.clip_state(p, 2) == "ready"
    # The version that ran free is ready again when it is picked, and so is the other one after it.
    p = long_shot.pick_clip(take3["id"], 2, last["versions"][0]["id"])
    assert long_shot.clip_state(p, 2) == "ready" and long_shot.clip_inputs(p, 2)["end"] is None
    p = long_shot.pick_clip(take3["id"], 2, p["plan"]["segments"][2]["versions"][0]["id"])
    assert long_shot.clip_state(p, 2) == "ready" and long_shot.clip_inputs(p, 2)["end"] == own


def test_a_failed_second_try_leaves_the_first_clip(take3, renders, faces, monkeypatch):
    made = []
    real = long_shot._render_clip

    def render(**kwargs):
        if len(made) == 1:
            made.append(None)
            raise RuntimeError("the card was taken")
        path = real(**kwargs)
        made.append(path)
        faces[path] = 0.4 if len(made) == 1 else 0.9
        return path

    monkeypatch.setattr(long_shot, "_render_clip", render)
    p = long_shot.run_clips(take3["id"])
    assert p["plan"]["segments"][0]["path"] == made[0] and long_shot.clip_state(p, 0) == "ready"
    assert not p.get("error")


def test_a_described_picture_is_made_from_the_one_before(takes, tmp_path, monkeypatch):
    monkeypatch.setattr(long_shot, "_edit_installed", lambda: True)
    p = pictures_take(tmp_path, 2)
    out = long_shot.edit_keyframes(p["id"], insert={"at": 2, "frame": "She stands at a frozen lake."})
    assert out["plan"]["keyframes"][2]["source"] == "edit"
    out = long_shot.edit_keyframes(p["id"], insert={"at": 0, "frame": "An empty forest."})
    assert out["plan"]["keyframes"][0]["source"] == "render"


def test_a_clip_by_clip_take_can_be_set_to_draw_each_picture(takes, tmp_path, monkeypatch):
    monkeypatch.setattr(long_shot, "_edit_installed", lambda: True)
    p = pictures_take(tmp_path, 1)
    long_shot.edit_keyframes(p["id"], insert={"at": 1, "frame": "A frozen lake."})
    sources = lambda p: [k["source"] for k in p["plan"]["keyframes"]]
    assert sources(long_shot.update_plan(p["id"], {"settings": {"keyframe_chain": "draw"}})) == ["file", "render"]
    assert sources(long_shot.update_plan(p["id"], {"settings": {"keyframe_chain": "edit"}})) == ["file", "edit"]


def test_a_place_added_later_is_still_made_from_the_opening_picture(takes, tmp_path, monkeypatch):
    monkeypatch.setattr(long_shot, "_edit_installed", lambda: True)
    p = pictures_take(tmp_path, 1)
    out = long_shot.edit_keyframes(p["id"], insert={"at": 1, "frame": "A frozen lake."})
    out["plan"]["who"] = "the ranger"
    out["plan"]["keyframes"][1].update(path=png(tmp_path, "lake"), status="done", change="A lake.", change_kind="place")
    long_shot.save(out)
    out = long_shot.edit_keyframes(p["id"], insert={"at": 2, "frame": "A stone gate."})
    keys = out["plan"]["keyframes"]
    assert keys[1]["source"] == "render" and keys[2]["source"] == "edit"
    keys[2]["change_kind"] = "place"
    assert long_shot._built_from(out["plan"], 2) == 0
    keys[2]["change_kind"] = "pose"
    assert long_shot._built_from(out["plan"], 2) == 1


# ── a clip that goes straight on from the one before ─────────────────────

def _clips_from(monkeypatch, tmp_path, frames=9):
    """Clips rendered as flat video files; answers what each was asked for."""
    asked = []

    def render(**kw):
        asked.append(kw)
        out = Path(kw["out_dir"]) / f"{kw['label']}_{len(asked)}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                        f"color=c=0x{40 + 20 * len(asked):02x}5a80:size=64x64:rate=16", "-frames:v", str(frames),
                        "-pix_fmt", "yuv420p", str(out)], check=True)
        return str(out)

    monkeypatch.setattr(long_shot, "_render_clip", render)
    monkeypatch.setattr(long_shot, "_smooth_joined", lambda pid, p, video, gpu: (video, None))
    return asked


@needs_ffmpeg
def test_clips_that_carry_on_are_made_in_turn_from_the_last_frame(takes, tmp_path, monkeypatch):
    take = long_shot.create(title="Walk", pictures=[png(tmp_path, "a")])
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "motion": "she walks"}]})
    for _ in range(2):
        take = long_shot.edit_keyframes(take["id"], insert={"carry": True})
    assert [s["motion"] for s in take["plan"]["segments"]] == ["she walks"] * 3
    assert states(take) == ["not_made", "waiting_clip", "waiting_clip"]
    asked = _clips_from(monkeypatch, tmp_path)
    p = long_shot.run_clips(take["id"])
    assert p["status"] == "done", p.get("error")
    keys = p["plan"]["keyframes"]
    # Each clip opens on its own picture and lands on none; the pictures after the first came from the clips.
    assert [[pin["path"] for pin in a["pinned"]] for a in asked] == [[k["path"]] for k in keys]
    assert [k.get("carried_from") for k in keys[1:]] == [s["path"] for s in p["plan"]["segments"][:2]]
    assert states(p) == ["ready"] * 3
    # A new first clip sends the ones after it back, and only those are made again.
    p = long_shot.run_clips(take["id"], redo=0)
    assert states(p) == ["ready", "out_of_date", "waiting_clip"]
    p = long_shot.run_clips(take["id"])
    assert len(asked) == 6 and states(p) == ["ready"] * 3 and p["status"] == "done"
    # A picture put in the place of a carried one: the clip before it lands on it again.
    p = long_shot.update_plan(take["id"], {"keyframes": [{"index": 1, "path": png(tmp_path, "b", (200, 20, 20))}]})
    assert states(p) == ["out_of_date", "out_of_date", "waiting_clip"]
    assert long_shot.clip_inputs(p, 0)["end"] == p["plan"]["keyframes"][1]["path"]


def _drawn(monkeypatch):
    """Pictures made from the one before, as flat ones; answers which picture each was made from."""
    made_from = []

    def edit(p, src, k, plan, out, seed):
        made_from.append(src)
        return png(Path(out).parent, Path(out).stem, (200, 30, 30)), None

    monkeypatch.setattr(long_shot, "_edit_still", edit)
    monkeypatch.setattr(long_shot, "_hold_face", lambda p, i, path, seed: path)
    return made_from


@needs_ffmpeg
def test_a_picture_made_from_a_carried_one_waits_for_its_clip(takes, tmp_path, monkeypatch):
    take = long_shot.create(title="Walk", pictures=[png(tmp_path, "a")])
    long_shot.edit_keyframes(take["id"], insert={"carry": True})
    long_shot.edit_keyframes(take["id"], insert={"frame": "she sits"})
    long_shot.update_plan(take["id"], {"keyframes": [{"index": 2, "source": "edit", "change": "she sits", "change_kind": "pose"}]})
    asked, made_from = _clips_from(monkeypatch, tmp_path), _drawn(monkeypatch)
    # Drawing the pictures alone cannot make it, and says what it waits for.
    p = long_shot.run_clips(take["id"], only=[])
    assert not asked and "Picture 3 is made from picture 2, which is the last frame of clip 1" in p["error"]
    p = long_shot.run_clips(take["id"])
    assert p["status"] == "done" and states(p) == ["ready"] * 3, p["error"]
    assert made_from == [p["plan"]["keyframes"][1]["path"]]


@needs_ffmpeg
def test_another_version_of_a_carried_clip_makes_the_clip_before_first(takes, tmp_path, monkeypatch):
    take = long_shot.create(title="Walk", pictures=[png(tmp_path, "a")])
    long_shot.edit_keyframes(take["id"], insert={"carry": True})
    asked = _clips_from(monkeypatch, tmp_path)
    before = long_shot.run_clips(take["id"])["plan"]["segments"][1]["path"]
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "motion": "she runs"}]})
    p = long_shot.run_clips(take["id"], redo=1)
    assert len(asked) == 4 and states(p) == ["ready"] * 2 and p["status"] == "done"
    assert p["plan"]["segments"][1]["versions"][0]["path"] == before


@needs_ffmpeg
def test_going_back_to_an_earlier_clip_keeps_the_one_made_after_it(takes, tmp_path, monkeypatch):
    take = long_shot.create(title="Walk", pictures=[png(tmp_path, "a")])
    long_shot.edit_keyframes(take["id"], insert={"carry": True})
    asked = _clips_from(monkeypatch, tmp_path)
    long_shot.run_clips(take["id"])
    p = long_shot.run_clips(take["id"], redo=0)
    assert len(asked) == 3 and states(p) == ["ready", "out_of_date"]
    long_shot.pick_clip(take["id"], 0, p["plan"]["segments"][0]["versions"][0]["id"])
    p = long_shot.run_clips(take["id"])
    assert len(asked) == 3 and states(p) == ["ready", "ready"] and p["status"] == "done"


@needs_ffmpeg
def test_a_clip_is_not_made_from_a_frame_that_could_not_be_taken(takes, tmp_path, monkeypatch):
    take = long_shot.create(title="Walk", pictures=[png(tmp_path, "a")])
    long_shot.edit_keyframes(take["id"], insert={"carry": True})
    asked = _clips_from(monkeypatch, tmp_path)
    long_shot.run_clips(take["id"])
    monkeypatch.setattr(long_shot, "_carry_picture", lambda *a: 1 / 0)
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "motion": "she runs"}]})
    p = long_shot.run_clips(take["id"])
    assert len(asked) == 3 and p["error"] == "Picture 2 could not be made: division by zero"


def test_going_on_from_a_last_clip_held_to_its_face_keeps_it(takes, tmp_path):
    take = pictures_take(tmp_path, 1)
    p = long_shot.load(take["id"])
    p["plan"]["segments"][0]["lands_back"] = True
    long_shot.save(p)
    made(take, 0)
    p = long_shot.edit_keyframes(take["id"], insert={"carry": True})
    assert states(p) == ["ready", "waiting_clip"]
    # A picture to land on is another clip.
    p = long_shot.edit_keyframes(take["id"], insert={"at": 1, "path": png(tmp_path, "b")})
    assert states(p)[0] == "out_of_date"


def test_a_carried_picture_through_undo_and_beside_a_brought_in_video(takes, tmp_path):
    from backend.services import long_take_history
    take = pictures_take(tmp_path, 3)
    long_shot.update_plan(take["id"], {"keyframes": [{"index": 1, "source": "carry"}]})
    long_take_history.change(take["id"], "undo")
    assert long_take_history.change(take["id"], "redo")["status"] == "keyframes_ready"
    p = long_shot.load(take["id"])
    p["plan"]["segments"][2]["own"] = {"path": "x.mp4", "frames": 9}
    long_shot.save(p)
    with pytest.raises(long_shot.LongShotError, match="brought in"):
        long_shot.update_plan(take["id"], {"keyframes": [{"index": 2, "source": "carry"}]})


def test_only_a_picture_with_a_clip_before_it_can_carry_on(takes, tmp_path):
    take = pictures_take(tmp_path, 3)
    with pytest.raises(long_shot.LongShotError, match="no clip before"):
        long_shot.update_plan(take["id"], {"keyframes": [{"index": 0, "source": "carry"}]})
    p = long_shot.update_plan(take["id"], {"keyframes": [{"index": 1, "source": "carry"}]})
    assert states(p) == ["not_made", "waiting_clip", "not_made"] and p["plan"]["keyframes"][1]["path"] is None
    # Deleting the first picture leaves nothing before it: it is an ordinary picture again.
    p = long_shot.edit_keyframes(take["id"], delete=0)
    assert p["plan"]["keyframes"][0]["source"] == "render"


@needs_ffmpeg
def test_a_carried_picture_gives_back_what_the_clip_lost(takes, tmp_path):
    import cv2
    import numpy as np
    rng = np.random.default_rng(3)
    scene = cv2.GaussianBlur(rng.integers(0, 255, (128, 128, 3), np.uint8), (0, 0), 1.2)
    opening = tmp_path / "scene.png"
    cv2.imwrite(str(opening), scene)
    take = long_shot.create(title="Walk", pictures=[str(opening)])
    p = long_shot.edit_keyframes(take["id"], insert={"carry": True})
    # The clip shows the scene darker and softer than it was given, as a rendered one does.
    worn = np.clip(cv2.GaussianBlur(scene, (0, 0), 0.65).astype(np.int16) - 5, 0, 255).astype(np.uint8)
    cv2.imwrite(str(tmp_path / "worn.png"), worn)
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "16", "-i", str(tmp_path / "worn.png"),
                    "-frames:v", "9", "-pix_fmt", "yuv444p", "-crf", "4", str(clip)], check=True)
    seg = p["plan"]["segments"][0]
    seg.update(path=str(clip), made_from={"start": p["plan"]["keyframes"][0]["path"]})
    got = cv2.imread(long_shot._carry_picture(p, 1, str(tmp_path / "out.png")))

    def off(picture):
        return abs(float(picture.mean()) - float(scene.mean()))

    def sharp(picture):
        return cv2.Laplacian(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()

    assert off(got) < 1.5 < off(worn)
    assert sharp(worn) < sharp(got) <= sharp(scene) * 1.05
    assert p["plan"]["keyframes"][1]["carried_from"] == str(clip)
    # A softer place later in the take is held to its own sharpness, not to the opening picture's.
    soft = tmp_path / "soft.png"
    fog = cv2.GaussianBlur(rng.normal(128, 400, (128, 128, 3)).astype(np.float32), (0, 0), 3)
    cv2.imwrite(str(soft), np.clip(fog, 0, 255).astype(np.uint8))
    long_shot.edit_keyframes(take["id"], insert={"at": 1, "path": str(soft)})
    p = long_shot.load(take["id"])
    clip = tmp_path / "soft.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "16", "-i", str(soft),
                    "-frames:v", "9", "-pix_fmt", "yuv444p", "-crf", "4", str(clip)], check=True)
    p["plan"]["segments"][1].update(path=str(clip), made_from={"start": p["plan"]["keyframes"][1]["path"]})
    assert sharp(cv2.imread(long_shot._carry_picture(p, 2, str(tmp_path / "out2.png")))) <= sharp(cv2.imread(str(soft))) * 1.6


@needs_ffmpeg
def test_colors_do_not_grow_from_handoff_to_handoff(takes, tmp_path):
    import cv2
    import numpy as np
    noise = np.random.default_rng(5).normal(0, 60, (128, 128, 3)).astype(np.float32)
    scene = np.clip(128 + cv2.GaussianBlur(noise, (0, 0), 6) * 6, 40, 215).astype(np.uint8)
    opening = tmp_path / "scene.png"
    cv2.imwrite(str(opening), scene)
    take = long_shot.create(title="Walk", pictures=[str(opening)])
    p = long_shot.edit_keyframes(take["id"], insert={"carry": True})

    def lab(img):
        return cv2.cvtColor(img.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)

    def carried(times):
        # The clip's reds, greens, blues and yellows are ``times`` as far apart as the picture's.
        x = lab(scene)
        mean = x.reshape(-1, 3).mean(axis=0)
        x = ((x - mean) * np.array([1, times, times], np.float32) + mean).astype(np.float32)
        cv2.imwrite(str(tmp_path / "wide.png"), np.clip(cv2.cvtColor(x, cv2.COLOR_LAB2BGR) * 255, 0, 255).astype(np.uint8))
        clip = tmp_path / f"wide{times}.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "16", "-i", str(tmp_path / "wide.png"),
                        "-frames:v", "9", "-pix_fmt", "yuv444p", "-crf", "4", str(clip)], check=True)
        p["plan"]["segments"][0].update(path=str(clip), made_from={"start": p["plan"]["keyframes"][0]["path"]})
        out = lab(cv2.imread(long_shot._carry_picture(p, 1, str(tmp_path / "out.png"))))
        return (out.reshape(-1, 3).std(axis=0) / lab(scene).reshape(-1, 3).std(axis=0))[1:]

    assert np.allclose(carried(1.08), 1.0, atol=0.03)  # what a handoff adds is taken off
    assert (carried(1.4) > 1.15).all()  # a scene that grew more colorful stays so
    assert np.allclose(carried(0.8), 0.8, atol=0.04)  # and one that grew grayer is not colored again


@needs_ffmpeg
def test_the_clip_estimate_learns_from_the_clips_made_here(takes, tmp_path, monkeypatch):
    big = {"segment_model": long_shot.SEGMENT_MODEL, "speed_profile": "standard", "width": 1280, "height": 736}
    small = {**big, "width": 832, "height": 480}
    said, said_small = long_shot.render_estimate(big, 81)["seconds"], long_shot.render_estimate(small, 81)["seconds"]
    assert long_shot.clip_estimate(big, 81) == long_shot.render_estimate(big, 81)
    # One slow try does not move it: the middle one counts.
    for took in (2 * said, 2 * said, 9 * said):
        long_shot._note_clip_time(big, 81, long_shot.SEGMENT_MODEL, took)
    got = long_shot.clip_estimate(big, 81)
    assert got["seconds"] == 2 * said and got["here"] and got["measured"]
    # A size not made here yet is scaled by how this machine did at the nearest one.
    assert abs(long_shot.clip_estimate(small, 81)["seconds"] - 2 * said_small) <= 1
    (long_shot.root_dir() / long_shot.CLIP_TIMES_FILE).write_text("not json")
    assert long_shot.clip_estimate(big, 81)["seconds"] == said


# ── one clip at a time, and what each clip made teaches the take ─────────

def test_one_clip_is_made_when_not_ready_and_made_again_when_ready(take3):
    assert long_shot.one_clip(take3["id"], 1) == ([1], None)
    made(take3, 1)
    assert long_shot.one_clip(take3["id"], 1) == (None, 1)
    with pytest.raises(long_shot.LongShotError, match="clips 1 to 3"):
        long_shot.one_clip(take3["id"], 3)


def test_making_one_clip_leaves_the_others_alone(take3, renders):
    p = long_shot.run_clips(take3["id"], only=[1])
    assert len(renders) == 1 and states(p) == ["not_made", "ready", "not_made"]


def test_the_chat_tool_makes_one_clip(takes, tmp_path, monkeypatch):
    from backend.tools import long_take_tools
    take = pictures_take(tmp_path, 3)
    started = []
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: started.append(a) or "task-1")
    monkeypatch.setattr(long_take_tools, "is_mcp_transport", lambda t: False)
    tool = long_take_tools.LongTakeStepTool()
    assert tool.execute(take_id=take["id"], action="render", clip=2).success
    made(take, 1)
    assert tool.execute(take_id=take["id"], action="render", clip=2).success
    assert [a[3:] for a in started] == [(take["id"], [1], None), (take["id"], None, 1)]
    assert not tool.execute(take_id=take["id"], action="render", clip=9).success


@needs_ffmpeg
def test_clips_ready_from_the_start_are_stitched_after_one_is_made(takes, tmp_path, monkeypatch):
    take = real_take(tmp_path, 3, [])
    monkeypatch.setattr(long_shot, "_render_clip", lambda **kw: clip(kw["out_dir"], kw["label"]))
    p = long_shot.run_clips(take["id"], only=[0])
    assert p["status"] == "keyframes_ready" and (p["finish"]["clips"], p["finish"]["of"]) == (1, 3)
    assert Path(p["final_path"]).is_file()
    # A clip made away from the start joins nothing yet, and the video stays as it was.
    first = p["final_path"]
    p = long_shot.run_clips(take["id"], only=[2])
    assert p["final_path"] == first and p["finish"]["clips"] == 1


@needs_ffmpeg
def test_a_clip_made_is_read_for_its_motion_and_its_joins(takes, tmp_path, monkeypatch):
    take = real_take(tmp_path, 3, [0])
    monkeypatch.setattr(long_shot, "_render_clip", lambda **kw: clip(kw["out_dir"], kw["label"]))
    p = long_shot.run_clips(take["id"], only=[1])
    one, two, three = p["plan"]["segments"]
    assert long_shot.motion_mark(two)["speed"] and len(long_shot.motion_mark(two)["zoom"]) == 3
    assert long_shot.motion_mark(one)  # the neighbour it joins is read too
    mark = long_shot.join_mark(p, 1)
    assert mark["paths"] == [one["path"], two["path"]] and "flagged" in mark and "pace" in mark
    assert long_shot.join_mark(p, 2) is None and not three.get("moves")
    assert all(isinstance(seg.get("motion") or "", str) for seg in (one, two, three))  # the notes are untouched
    # A join is the join of the two files it was read from: another clip there, and it is not shown.
    p["plan"]["segments"][0]["path"] = clip(tmp_path, "other")
    assert long_shot.join_mark(p, 1) is None


def test_pace_across_a_join():
    still = {"speed": [0.01, 0.01, 0.01], "zoom": [0.0, 0.0, 0.0]}
    walk = {"speed": [1.0, 1.0, 1.0], "zoom": [0.0, 0.0, 0.0]}
    fast = {"speed": [2.0, 2.0, 2.0], "zoom": [0.0, 0.0, 0.0]}
    assert long_shot.join_pace(still, still) == {"of": "speed", "ratio": None, "flagged": False}
    assert long_shot.join_pace(walk, walk) == {"of": "speed", "ratio": 1.0, "flagged": False}
    assert long_shot.join_pace(walk, fast) == {"of": "speed", "ratio": 2.0, "flagged": True}
    assert long_shot.join_pace(still, walk)["flagged"]
    assert long_shot.ends_still(still) and not long_shot.ends_still(walk)


def test_the_wand_is_told_how_the_clip_before_ends():
    from backend.services import long_take_wand
    plan = {"keyframes": [{"t": 0}, {"t": 5}, {"t": 10}],
            "segments": [{"motion": ""}, {"motion": "", "after": "moving"}]}
    lines = long_take_wand._stretch_lines(plan, {}, {"motion": "", "seconds": 5, "after": "still"})
    assert "already made" not in lines[0]
    assert "still moving as it ends" in lines[1] and "comes to rest" in lines[2]


# ── a clip's length, set without a song ──────────────────────────────────

def test_a_set_length_is_rendered_at_that_length_from_the_same_seed(take3, renders):
    long_shot.run_clips(take3["id"])
    before = long_shot.load(take3["id"])["plan"]["segments"]
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 3}]})
    assert states(p) == ["out_of_date", "ready", "ready"]
    assert p["plan"]["segments"][0]["clip_frames"] == 49
    assert p["layout"]["total_s"] == 13.0 and [k["t"] for k in p["plan"]["keyframes"]] == [0.0, 3.0, 8.0]
    p = long_shot.run_clips(take3["id"])
    assert len(renders) == 4 and renders[3]["frames"] == 49 and renders[3]["pinned"][-1]["frame"] == 48
    assert renders[3]["seed"] == renders[0]["seed"]
    seg = p["plan"]["segments"][0]
    assert seg["versions"][0]["path"] == before[0]["path"]  # the draft is kept
    assert [s["path"] for s in p["plan"]["segments"][1:]] == [s["path"] for s in before[1:]]
    assert states(p) == ["ready"] * 3


def test_going_back_to_a_length_already_made_renders_nothing(take3, renders):
    long_shot.run_clips(take3["id"])
    first = long_shot.load(take3["id"])["plan"]["segments"][0]["path"]
    long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 3}]})
    short = long_shot.run_clips(take3["id"])["plan"]["segments"][0]["path"]
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 5}]})
    assert "clip_frames" not in p["plan"]["segments"][0] and p["layout"]["total_s"] == long_shot.clip_layout(3)["total_s"]
    p = long_shot.run_clips(take3["id"])
    seg = p["plan"]["segments"][0]
    assert len(renders) == 4 and seg["path"] == first
    assert [v["path"] for v in seg["versions"]] == [short]


def test_a_length_outside_what_the_model_renders_is_refused(take3):
    with pytest.raises(long_shot.LongShotError, match="2.5 to 5 seconds"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 1}]})
    with pytest.raises(long_shot.LongShotError, match="2.5 to 5 seconds"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 8}]})
    assert long_shot.clip_length_view(long_shot.load(take3["id"])) == {"min_s": 2.5, "max_s": 5.0, "step_s": 0.25}


def test_a_take_with_no_length_set_is_as_it_was(take3):
    p = long_shot.load(take3["id"])
    assert not long_shot._timed(p) and "frames" not in long_shot.clip_inputs(p, 0)
    assert p["layout"] == long_shot.clip_layout(3)


def test_picking_an_earlier_version_brings_its_length_back(take3, renders):
    long_shot.run_clips(take3["id"])
    long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "span_s": 3}]})
    seg = long_shot.run_clips(take3["id"])["plan"]["segments"][1]
    p = long_shot.pick_clip(take3["id"], 1, seg["versions"][0]["id"])
    assert "clip_frames" not in p["plan"]["segments"][1] and states(p) == ["ready"] * 3
    p = long_shot.pick_clip(take3["id"], 1, p["plan"]["segments"][1]["versions"][0]["id"])
    assert p["plan"]["segments"][1]["clip_frames"] == 49 and states(p) == ["ready"] * 3 and len(renders) == 4


@needs_ffmpeg
def test_a_clip_that_runs_free_is_shortened_by_cutting_it(takes, tmp_path, monkeypatch):
    take = pictures_take(tmp_path, 2)
    calls = []
    monkeypatch.setattr(long_shot, "_render_clip",
                        lambda **kw: calls.append(kw) or clip(kw["out_dir"], f"{kw['label']}_{len(calls)}", kw["frames"]))
    long_shot.run_clips(take["id"])
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 1, "span_s": 3}]})
    assert long_shot.next_make(p, 1)["by"] == "cut" and long_shot.next_make(p, 0) is None
    p = long_shot.run_clips(take["id"])
    seg = p["plan"]["segments"][1]
    assert len(calls) == 2  # nothing rendered for the shorter clip
    assert long_shot._probe(seg["path"])["frames"] == 49 and long_shot._probe(seg["versions"][0]["path"])["frames"] == 81
    assert states(p) == ["ready", "ready"]


def test_the_view_serves_lengths(client, takes, tmp_path, renders):
    take = pictures_take(tmp_path, 3)
    long_shot.run_clips(take["id"])
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "span_s": 3}]})
    long_shot.run_clips(take["id"])
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "span_s": 4}]})
    long_shot.run_clips(take["id"])
    body = client.get(f"/api/long-shot/{take['id']}").get_json()
    rows = body["plan"]["segments"]
    assert [(r["start_s"], r["length_s"]) for r in rows] == [(0.0, 4.0), (4.0, 5.0), (9.0, 5.0)]
    assert rows[0]["length_set"] and "length_set" not in rows[1] and "clip_frames" in rows[0]
    assert [v["length_s"] for v in rows[0]["versions"]] == [3.0, None]
    assert body["clip_length"] == {"min_s": 2.5, "max_s": 5.0, "step_s": 0.25}


def test_a_length_is_refused_on_a_video_brought_in(take3):
    p = long_shot.load(take3["id"])
    p["plan"]["segments"][0]["own"] = {"path": "x.mp4", "name": "x.mp4", "frames": 40}
    long_shot.save(p)
    with pytest.raises(long_shot.LongShotError, match="plays as it is"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 3}]})


def test_a_set_length_follows_the_model_it_renders_on(monkeypatch):
    assert long_shot._length_on(long_shot.SEGMENT_MODEL, 49, 81) == 49
    assert long_shot._length_on(long_shot.SEGMENT_MODEL, 47, 81) == 45  # onto the frame grid
    assert long_shot._length_on(long_shot.SEGMENT_MODEL, 21, 81) == 41  # not under the shortest
    assert long_shot._length_on(long_shot.SEGMENT_MODEL, 97, 81) == 81


def test_one_clip_draws_only_the_pictures_it_is_made_from(takes, tmp_path, renders, monkeypatch):
    take = pictures_take(tmp_path, 2)
    long_shot.edit_keyframes(take["id"], insert={"at": 2, "frame": "a red barn at dusk"})
    drawn = []
    monkeypatch.setattr(long_shot, "_draw_clip_picture", lambda p, i, held, failed: drawn.append(i))
    p = long_shot.run_clips(take["id"], only=[0])
    assert drawn == [] and long_shot.clip_state(p, 0) == "ready"


@needs_ffmpeg
def test_a_stitch_of_the_clips_so_far_says_so_and_is_replaced_not_kept(takes, tmp_path, monkeypatch):
    take = real_take(tmp_path, 3, [])
    monkeypatch.setattr(long_shot, "_render_clip", lambda **kw: clip(kw["out_dir"], kw["label"]))
    p = long_shot.run_clips(take["id"], only=[0])
    first = p["final_path"]
    assert p["finish"]["so_far"] and p["finish"]["unsmoothed"] == long_shot.SO_FAR_SAYS[long_shot.UNSMOOTHED_WAITS_FOR_CLIPS]
    p = long_shot.run_clips(take["id"], only=[1])
    assert p["finish"]["clips"] == 2 and not Path(first).exists() and not p.get("versions")


def test_the_clips_route_makes_one_clip_either_way(client, take3, monkeypatch):
    sent = []
    monkeypatch.setattr(long_shot, "start_stage", lambda *a: sent.append(a[3:]) or "task-1")
    assert client.post(f"/api/long-shot/{take3['id']}/clips", json={"one": 1}).status_code == 202
    made(take3, 1)
    assert client.post(f"/api/long-shot/{take3['id']}/clips", json={"one": 1}).status_code == 202
    assert sent == [(take3["id"], [1], None), (take3["id"], None, 1)]
    assert client.post(f"/api/long-shot/{take3['id']}/clips", json={"one": 9}).status_code == 400


def test_a_length_change_keeps_the_seed_even_when_the_face_changed(takes, tmp_path, renders, monkeypatch):
    take = pictures_take(tmp_path, 2)
    shares = iter([0.3, 0.5] + [0.3] * 10)
    monkeypatch.setattr(long_shot, "_clip_face", lambda p, i, path: {"path": path, "held": False, "share": next(shares)})
    p = long_shot.run_clips(take["id"], only=[0])
    seg = p["plan"]["segments"][0]
    # First made: the face changed, so it was tried once more, and the second try is the clip.
    assert len(renders) == 2 and seg["face_second"] and seg["seed"] == renders[1]["seed"] != renders[0]["seed"]
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "span_s": 3}]})
    p = long_shot.run_clips(take["id"], only=[0])
    seg = p["plan"]["segments"][0]
    # Made again for its length alone: one render, from the seed the clip had, and no other try takes its place.
    assert len(renders) == 3 and renders[2]["seed"] == renders[1]["seed"] == seg["seed"] and renders[2]["frames"] == 49
    assert "face_second" not in seg and long_shot.held_face(seg) is False  # the changed face is still marked
    # Back to the first length: the clip made at it is taken up again, nothing renders.
    long_shot.update_plan(take["id"], {"segments": [{"index": 0, "span_s": 5}]})
    p = long_shot.run_clips(take["id"], only=[0])
    assert len(renders) == 3 and long_shot.clip_state(p, 0) == "ready"


# ── headings and bridge points ───────────────────────────────────────────────

def test_a_heading_is_read_by_the_clip_and_sends_it_back(take3, renders):
    long_shot.run_clips(take3["id"])
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "heading": "toward"}]})
    assert states(p) == ["ready", "out_of_date", "ready"]
    said = long_shot.clip_inputs(p, 1)["prompt"]
    assert "straight toward the camera" in said and "moves backward in front of them" in said
    assert "toward the camera" not in long_shot.clip_inputs(p, 0)["prompt"]
    p = long_shot.run_clips(take3["id"])
    assert len(renders) == 4 and "straight toward the camera" in renders[3]["prompt"]
    # Cleared, the clip made before the heading is the clip again and nothing renders.
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "heading": None}]})
    assert "heading" not in p["plan"]["segments"][1]
    long_shot.run_clips(take3["id"])
    assert len(renders) == 4 and states(long_shot.load(take3["id"])) == ["ready"] * 3


def test_a_bridge_point_directs_the_clip_on_each_side_of_its_join(take3, renders):
    long_shot.run_clips(take3["id"])
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "come_to_rest"}]})
    # Coming to rest is told to the clip that ends at the join, and only to it.
    assert "comes to a stop" in long_shot.clip_inputs(p, 0)["prompt"]
    assert "comes to a stop" not in long_shot.clip_inputs(p, 1)["prompt"]
    assert states(p) == ["out_of_date", "ready", "ready"]
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "character_turn"}]})
    assert "turns around on the spot" in long_shot.clip_inputs(p, 1)["prompt"]
    assert states(p) == ["ready", "out_of_date", "ready"]


def test_directions_that_cannot_count_are_refused(take3):
    with pytest.raises(long_shot.LongShotError, match="heads one of: toward, away"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "heading": "left"}]})  # its trial did not hold
    with pytest.raises(long_shot.LongShotError, match="A bridge point is one of: continue, character_turn, come_to_rest"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "camera_turn"}]})  # its trial did not hold
    with pytest.raises(long_shot.LongShotError, match="between two clips"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "bridge_point": "continue"}]})
    p = long_shot.load(take3["id"])
    p["plan"]["segments"][0]["own"] = {"path": "x.mp4", "name": "x.mp4", "frames": 40}
    long_shot.save(p)
    with pytest.raises(long_shot.LongShotError, match="plays as it is"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "heading": "away"}]})
    with pytest.raises(long_shot.LongShotError, match="plays as it is"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "come_to_rest"}]})
    # A bridge point that only directs the clip after the video is taken.
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "start_moving"}]})
    assert p["plan"]["segments"][1]["bridge_point"] == "start_moving"


def test_carrying_on_keeps_a_picture_the_person_brought(take3):
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "continue"}]})
    assert p["plan"]["keyframes"][1]["source"] == "file" and p["plan"]["keyframes"][1]["path"]
    assert "carries straight on" in long_shot.clip_inputs(p, 1)["prompt"]


def test_a_heading_is_checked_against_the_faces_the_clip_shows():
    from backend.services import long_take_bridge_points as bp
    front, behind, mixed = {"seen": 5, "frames": 6}, {"seen": 0, "frames": 6}, {"seen": 2, "frames": 6}
    assert (bp.heading_read(front), bp.heading_read(behind), bp.heading_read(mixed)) == ("toward", "away", None)
    assert bp.heading_kept({"heading": "toward"}, front) is True and bp.heading_kept({"heading": "toward"}, behind) is False
    assert bp.heading_kept({"heading": "away"}, behind) is True and bp.heading_kept({"heading": "away"}, front) is False
    # A side view is only ever found wrong: no frontal face cannot tell a profile from a back.
    assert bp.heading_kept({"heading": "left"}, front) is False and bp.heading_kept({"heading": "left"}, behind) is None
    assert bp.heading_kept({"heading": "toward"}, mixed) is None
    assert bp.heading_kept({"heading": "toward"}, {"score": 0.8, "held": True}) is None  # read before frames were counted
    assert bp.heading_kept({}, front) is None and bp.heading_kept({"heading": "toward"}, None) is None


def test_a_heading_decides_the_view_of_a_picture_the_take_draws(take3):
    from backend.services import long_take_bridge_points as bp
    p = long_shot.load(take3["id"])
    # Drawn from its text, as a row edit leaves every picture the take made.
    p["plan"]["keyframes"][2].update(source="render", change="He is further down the street.", status="done")
    long_shot.save(p)
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 2, "heading": "away"}]})
    keys, segs = p["plan"]["keyframes"], p["plan"]["segments"]
    assert (keys[2]["source"], keys[2]["status"]) == ("edit", "stale") and keys[1]["status"] == "done"  # the person's own picture stays
    told = long_shot.keyframe_instruction(p["plan"], keys[2])
    assert "He is further down the street." in told and "seen from behind" in told
    assert "seen from behind" not in long_shot.keyframe_instruction(p["plan"], keys[1])
    # A turn at the join: the clip opens in the view of the clip before and turns, so its picture shows that view.
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "heading": "toward"},
                                                          {"index": 2, "bridge_point": "character_turn"}]})
    segs = p["plan"]["segments"]
    assert [bp.picture_view(segs, k) for k in range(3)] == [None, "toward", "toward"]
    assert "seen from the front" in long_shot.keyframe_instruction(p["plan"], p["plan"]["keyframes"][2])


def test_a_bridge_point_is_checked_against_the_clips_as_made():
    from backend.services import long_take_bridge_points as bp
    floors = (0.05, 0.05)
    moving, resting = {"speed": [2.0, 2.0, 2.0], "zoom": [0.3, 0.3, 0.3]}, {"speed": [2.0, 0.01, 1.0], "zoom": [0.3, 0.0, 0.2]}
    sets_off = {"speed": [0.01, 2.0, 1.0], "zoom": [0.0, 0.3, 0.2]}
    assert bp.bridge_kept("come_to_rest", None, resting, moving, floors) is True
    assert bp.bridge_kept("come_to_rest", None, moving, moving, floors) is False
    assert bp.bridge_kept("start_moving", None, moving, sets_off, floors) is True
    assert bp.bridge_kept("start_moving", None, moving, moving, floors) is False
    # Held by its second pin, an opening still reads at the level grain alone gives; told in words only, it does not.
    held = {"speed": [0.0509, 3.2934, 4.67], "zoom": [0.017, 0.4637, 0.5504]}
    told = {"speed": [0.5283, 3.2385, 4.2974], "zoom": [0.2511, 0.531, 0.7653]}
    assert bp.bridge_kept("start_moving", None, moving, held, floors) is True
    assert bp.bridge_kept("start_moving", None, moving, told, floors) is False
    assert bp.bridge_kept("continue", {"flagged": False, "pace": {"flagged": True}}, moving, moving, floors) is False
    assert bp.bridge_kept("continue", {"flagged": False}, moving, moving, floors) is None  # the pace was not read
    assert bp.bridge_kept("continue", {"flagged": False, "pace": {"flagged": False}}, moving, moving, floors) is True
    assert bp.bridge_kept("character_turn", {"flagged": False}, moving, moving, floors) is None  # a turn is not measured
    assert bp.bridge_kept("come_to_rest", None, None, moving, floors) is None


def test_the_view_serves_directions_and_a_planned_change_of_pace(client, takes, tmp_path, renders):
    take = pictures_take(tmp_path, 3)
    long_shot.run_clips(take["id"])
    long_shot.update_plan(take["id"], {"segments": [{"index": 1, "heading": "toward", "bridge_point": "come_to_rest"}]})
    long_shot.run_clips(take["id"])
    p = long_shot.load(take["id"])
    segs = p["plan"]["segments"]
    segs[0]["moves"] = {"path": segs[0]["path"], "speed": [2.0, 0.01, 1.0], "zoom": [0.3, 0.0, 0.2]}
    segs[1]["moves"] = {"path": segs[1]["path"], "speed": [2.0, 2.0, 2.0], "zoom": [0.3, 0.3, 0.3]}
    segs[1]["likeness"] = {"path": segs[1]["path"], "score": None, "held": None, "share": 0.0, "seen": 0, "frames": 6}
    segs[1]["join"] = {"paths": [segs[0]["path"], segs[1]["path"]], "ratio": 1.0, "flagged": False,
                       "pace": {"of": "speed", "ratio": 200.0, "flagged": True}}
    long_shot.save(p)
    body = client.get(f"/api/long-shot/{take['id']}").get_json()
    row = body["plan"]["segments"][1]
    assert (row["heading"], row["heading_read"], row["heading_kept"]) == ("toward", "away", False)
    assert (row["bridge_point"], row["bridge_kept"]) == ("come_to_rest", True)
    # Placed again after a change, it is not judged on the clip made before it was placed.
    long_shot.update_plan(take["id"], {"segments": [{"index": 1, "bridge_point": None}]})
    long_shot.run_clips(take["id"])
    long_shot.update_plan(take["id"], {"segments": [{"index": 1, "bridge_point": "come_to_rest"}]})
    again = client.get(f"/api/long-shot/{take['id']}").get_json()["plan"]["segments"]
    assert (again[0]["state"], again[1]["bridge_kept"]) == ("out_of_date", None)
    assert row["join"]["pace"] == {"of": "speed", "ratio": 200.0, "flagged": False, "planned": True}
    assert body["directions"] == {"headings": ["toward", "away"],
                                  "bridges": ["continue", "character_turn", "come_to_rest", "start_moving"]}
    assert body["plan"]["segments"][0]["heading_kept"] is None


def test_a_clip_told_to_turn_away_is_not_made_again_for_its_face(take3):
    p = long_shot.load(take3["id"])
    assert long_shot._face_worth_retry(p, 1) is True
    p["plan"]["segments"][1]["bridge_point"] = "character_turn"
    assert long_shot._face_worth_retry(p, 1) is False
    p["plan"]["segments"][1].pop("bridge_point")
    p["plan"]["segments"][1]["heading"] = "away"
    assert long_shot._face_worth_retry(p, 1) is False
    p["plan"]["segments"][1]["heading"] = "toward"
    assert long_shot._face_worth_retry(p, 1) is True


def test_a_clip_seen_from_behind_is_not_told_what_the_character_looks_like_from_the_front(take3):
    p = long_shot.load(take3["id"])
    p["plan"]["who"] = "a man in a white shirt and a bow tie"
    long_shot.save(p)
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "heading": "away"}, {"index": 2, "heading": "toward"}]})
    away, toward = long_shot.clip_inputs(p, 1)["prompt"], long_shot.clip_inputs(p, 2)["prompt"]
    assert "bow tie" not in away and "without ever turning around" in away
    assert "bow tie" in toward and "bow tie" in long_shot.clip_inputs(p, 0)["prompt"]
    # A clip that opens from the front and turns away still says who turns.
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "character_turn"}]})
    assert "bow tie" in long_shot.clip_inputs(p, 1)["prompt"]


def test_coming_to_rest_and_setting_off_pin_the_join_picture_a_second_time(take3, renders):
    long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "come_to_rest"}]})
    long_shot.run_clips(take3["id"], only=[0, 1])
    rest, plain = renders[0]["pinned"], renders[1]["pinned"]
    assert [(Path(x["path"]).name == Path(rest[-1]["path"]).name, x["frame"]) for x in rest] == [(False, 0), (True, 68), (True, 80)]
    assert [x["frame"] for x in plain] == [0, 80]
    long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": "start_moving"}]})
    p = long_shot.load(take3["id"])
    assert states(p)[:2] == ["out_of_date", "out_of_date"]
    long_shot.run_clips(take3["id"], only=[0, 1])
    assert [x["frame"] for x in renders[2]["pinned"]] == [0, 80]
    sets_off = renders[3]["pinned"]
    assert [x["frame"] for x in sets_off] == [0, 12, 80] and sets_off[0]["path"] == sets_off[1]["path"]
    # The last clip runs free: there is no picture to rest on, so it is told in words only.
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "bridge_point": None}]})
    assert "rests" not in long_shot.clip_inputs(p, 2) and "opens_still" not in long_shot.clip_inputs(p, 0)


def test_a_length_change_says_what_is_made_again_and_what_is_kept(take3, renders):
    long_shot.run_clips(take3["id"])
    dry = long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 3}]}, dry_run=True)
    seed = long_shot.load(take3["id"])["plan"]["segments"][0]["made_from"]["seed"]
    assert dry["clips_to_remake"] == [0] and dry["clips_kept"] == [1, 2]
    assert dry["next"] == [{"index": 0, "seed": seed, "length_s": 3.0, "by": "render"}]
    long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 3}]})
    p = long_shot.run_clips(take3["id"])
    assert renders[-1]["seed"] == seed and renders[-1]["frames"] == 49
    assert long_shot.made_view(p, p["plan"]["segments"][0]) == {"seed": seed, "length_s": 3.0}
    # Back to the length it had: the version kept from then is that clip, so nothing would be rendered.
    dry = long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 5}]}, dry_run=True)
    assert dry["next"] == [{"index": 0, "seed": seed, "length_s": 5.0, "by": "version"}]


def test_a_clip_not_rendered_adds_nothing_to_the_estimate(take3, renders, monkeypatch):
    monkeypatch.setattr(long_shot, "clip_estimate", lambda settings, frames: {"seconds": frames})
    one = {"seconds": 81}
    p = long_shot.load(take3["id"])
    assert long_shot.to_make_estimate_s(p, one, 3) == 243
    long_shot.run_clips(take3["id"])
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 3}]})
    assert long_shot.to_make_estimate_s(p, one, 1) == 49
    long_shot.run_clips(take3["id"])
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "span_s": 5}]})
    assert states(p)[0] == "out_of_date" and long_shot.to_make_estimate_s(p, one, 1) == 0


# ── a described video: separate shots joined by cuts ─────────────────────

def _shots_reply(n, **first):
    person = {"id": "P1", "called": "the baker", "looks": "a stout man in his sixties", "face": "a gray mustache",
              "wears": "a white apron", "at": "left"}
    places = [{"id": "L1", "called": "the bakery", "looks": "a brick room under one bulb", "holds": ["a steel oven by the wall", "a long wooden table"]},
              {"id": "L2", "called": "the street", "looks": "wet cobbles before sunrise", "holds": ["a green van by the curb", "a row of shutters"]}]
    frames = ["wide shot", "close-up", "medium shot"]
    shots = [{"who": [{"id": "P1", "seen": "face"}], "where": "L2" if i == n - 1 else "L1", "framing": frames[i % 3],
              "action": f"P1 does step {i}.", "around": "the table stands behind him", "detail": "flour on his sleeve",
              "motion": f"P1 kneads the dough, step {i}. The camera holds still."} for i in range(n)]
    shots[0].update(first)
    return {"title": "Before the town wakes", "people": [person], "places": places, "look": "blue hour", "shots": shots}


@pytest.fixture()
def director(monkeypatch):
    """The Director answering from ``replies``; what it was asked is kept."""
    from backend.services import director_service
    replies, asked = [], []

    def ask(messages, schema, **kw):
        asked.append((messages, schema))
        return json.loads(json.dumps(replies.pop(0))), {"seconds": 1.0}
    monkeypatch.setattr(director_service, "ask", ask)
    monkeypatch.setattr(director_service, "scene_model", lambda preferred=None: "gemma4:12b")
    return replies, asked


def test_a_described_video_is_a_row_of_separate_shots(takes, director):
    replies, asked = director
    replies.append(_shots_reply(3))
    p = long_shot.run_plan(long_shot.create("a baker before dawn", 15, shots=True)["id"])
    assert p["status"] == "planned", p.get("error")
    plan = p["plan"]
    assert [k["source"] for k in plan["keyframes"]] == ["render"] * 3
    assert [bool(k.get("cut")) for k in plan["keyframes"]] == [False, True, True]
    assert [s["motion"] for s in plan["segments"]] == [f"The baker kneads the dough, step {i}. The camera holds still." for i in range(3)]
    assert p["title"] == "Before the town wakes" and plan["look"] == "Blue hour" and "who" not in plan
    first, close, last = (k["frame"] for k in plan["keyframes"])
    assert "a stout man in his sixties, a gray mustache, wearing a white apron" in first and "a brick room under one bulb" in first
    assert "In the bakery" in close and "brick" not in close and "wet cobbles" in last and "brick" not in last
    assert asked[0][1]["properties"]["shots"]["minItems"] == 3 and not plan["small_planner"]
    assert p["settings"]["hold_face"] is False
    assert plan["keyframes"][1]["says"] == "Close-up. The baker does step 1."
    edited = long_shot.update_plan(p["id"], {"keyframes": [{"index": 1, "frame": "Hands in flour."}]})
    assert "says" not in edited["plan"]["keyframes"][1] and edited["plan"]["keyframes"][1]["cut"] is True


def test_a_shot_ends_where_the_next_begins_only_without_a_cut(takes, director, tmp_path):
    director[0].append(_shots_reply(3))
    p = long_shot.run_plan(long_shot.create("a baker before dawn", 15, shots=True)["id"])
    for i, k in enumerate(p["plan"]["keyframes"]):
        picture = tmp_path / f"s{i}.png"
        picture.write_bytes(b"p%d" % i)
        k.update(path=str(picture), status="done")
    long_shot.save(p)
    assert [long_shot.clip_inputs(p, i)["end"] for i in range(3)] == [None] * 3
    assert [e["drop"] for e in long_shot.song_timeline(p)] == [0, 0, 0]
    made(p, 0), made(p, 1)
    # Another picture in the second shot leaves the first shot's clip as it is.
    p = long_shot.load(p["id"])
    p["plan"]["keyframes"][1]["path"] = str(tmp_path / "s2.png")
    assert [long_shot.clip_state(p, i) for i in range(2)] == ["ready", "out_of_date"]
    # Without the cut the clip travels to the next picture again, and the picture stays.
    p = long_shot.update_plan(p["id"], {"keyframes": [{"index": 1, "cut": False}]})
    assert p["plan"]["keyframes"][1]["status"] == "done" and long_shot.clip_inputs(p, 0)["end"]
    assert long_shot.update_plan(p["id"], {"keyframes": [{"index": 1, "cut": True}]})["plan"]["keyframes"][1]["cut"] is True


@pytest.mark.parametrize("wrong, says", [
    ({"action": "The camera sees P1."}, "speaks of the camera"),
    ({"where": "L4"}, "a place that is not in"),
    ({"action": "P1 does step 1."}, "the same action"),
])
def test_a_shot_list_with_a_fault_goes_back_once(takes, director, wrong, says):
    replies, asked = director
    replies += [_shots_reply(3, **wrong), _shots_reply(3)]
    p = long_shot.run_plan(long_shot.create("a baker before dawn", 15, shots=True)["id"])
    assert p["status"] == "planned" and len(asked) == 2 and says in asked[1][0][-1]["content"]


def test_planning_a_described_video_again_keeps_its_pictures(takes, director, tmp_path):
    director[0].extend([_shots_reply(3), _shots_reply(3)])
    p = long_shot.run_plan(long_shot.create("a baker before dawn", 15, shots=True)["id"])
    picture = tmp_path / "mine.png"
    picture.write_bytes(b"mine")
    p = long_shot.update_plan(p["id"], {"keyframes": [{"index": 1, "path": str(picture)}]})
    p = long_shot.run_plan(p["id"])
    assert p["plan"]["keyframes"][1]["source"] == "file" and p["plan"]["keyframes"][1]["cut"] is True
    assert len(p["plan"]["segments"]) == 3


def test_describing_without_the_planner_offers_to_install_it(client, monkeypatch):
    from backend.utils import ollama_resource_manager as orm
    monkeypatch.setattr(orm, "get_system_resources", lambda: {"gpu_total_mb": 16000.0})
    monkeypatch.setattr(orm, "ollama_tags_if_up", lambda *a, **k: [])
    before = len(long_shot.list_projects()) if hasattr(long_shot, "list_projects") else None
    resp = client.post("/api/long-shot", json={"brief": "a baker before dawn", "duration_s": 15, "shots": True})
    body = resp.get_json()
    assert resp.status_code == 409 and body["missing_model"] == "gemma4:12b"
    assert body["install"] == {"kind": "ollama", "body": {"model": "gemma4:12b"}}
    monkeypatch.setattr(orm, "get_system_resources", lambda: {"gpu_total_mb": 6000.0})
    small = client.post("/api/long-shot", json={"brief": "a baker", "shots": True}).get_json()
    assert small["missing_model"] == "qwen3.5:4b" and "without a large graphics card" in small["error"]
    monkeypatch.setattr(orm, "ollama_tags_if_up", lambda *a, **k: None)
    assert client.post("/api/long-shot", json={"brief": "a baker", "shots": True}).get_json()["install"] is None
    assert before is None or len(long_shot.list_projects()) == before


def test_a_smoothed_cut_keeps_no_frame_of_both_shots(tmp_path):
    import numpy as np
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    # Two shots of 8 frames, smoothed to twice that: dark, then one mixed frame (15), then light.
    for i in range(32):
        Image.new("RGB", (64, 64), (20,) * 3 if i < 15 else (120,) * 3 if i == 15 else (220,) * 3).save(tmp_path / f"f{i:02d}.png")
    video = str(tmp_path / "smooth.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-framerate", "32", "-i", str(tmp_path / "f%02d.png"), "-c:v", "libx264", "-crf", "10",
                    "-pix_fmt", "yuv420p", video], check=True)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", long_shot._clean_cuts(video, [8]), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         check=True, capture_output=True).stdout
    light = [round(float(f.mean())) for f in np.frombuffer(raw, np.uint8).reshape(-1, 64, 64)]
    assert len(light) == 32 and all(x < 40 for x in light[:16]) and all(x > 200 for x in light[16:])


def test_a_wanted_cut_is_not_measured_as_a_jump(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    for i in range(60):  # three shots of 20 frames, each a bar moving over its own gray
        frame = Image.new("RGB", (320, 180), (40 + 80 * (i // 20),) * 3)
        frame.paste((250, 250, 250), (20 + i * 3, 40, 60 + i * 3, 140))
        frame.save(tmp_path / f"c{i:02d}.png")
    video = str(tmp_path / "cuts.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-framerate", "16", "-i", str(tmp_path / "c%02d.png"), "-c:v", "libx264", "-crf", "10",
                    "-pix_fmt", "yuv420p", video], check=True)
    told = long_shot.continuity_report(video, [20, 40], still_floor=True)
    assert all(row["flagged"] for row in told["rows"]) and "cuts" not in told
    one = long_shot.continuity_report(video, [20, 40], still_floor=True, extended=True, cuts=[20])
    assert one["cuts"] == [20] and [(row["seam"], row["frame"]) for row in one["rows"]] == [(1, 40)]
    assert 20 not in [row["frame"] for row in one["hardest_jumps"]] and [row["frame"] for row in one["extended"]["rows"]] == [40]
    both = long_shot.continuity_report(video, [20, 40], still_floor=True, extended=True, cuts=[20, 40])
    assert both["rows"] == [] and not any(row["flagged"] for row in both["hardest_jumps"])


def test_the_clip_after_a_cut_has_no_join_to_judge(take3):
    for i in range(3):
        made(take3, i)
    p = long_shot.load(take3["id"])
    segs = p["plan"]["segments"]
    segs[1]["join"] = {"paths": [segs[0]["path"], segs[1]["path"]], "ratio": 9.4, "flagged": True}
    assert long_shot.join_mark(p, 1)["flagged"]
    p["plan"]["keyframes"][1]["cut"] = True
    assert long_shot.join_mark(p, 1) is None and long_shot.direction_view(p, 1)["join"] is None

