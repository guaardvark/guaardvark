"""Local edit history and completed renders. Media paths are write-once."""
from copy import deepcopy
from pathlib import Path
import shutil
import uuid

FIELDS = ("brief", "title", "style", "duration_s", "layout", "settings", "plan",
          "start_image", "end_image", "final_path", "raw_path", "final_stale", "render", "seams", "song")
LIMIT = 30


def snapshot(project):
    return deepcopy({k: project.get(k) for k in FIELDS})


def record(project):
    project.setdefault("undo", []).append(snapshot(project))
    project["undo"] = project["undo"][-LIMIT:]
    project["redo"] = []


def remember_render(project, when):
    versions = project.setdefault("versions", [])
    if (project.get("finish") or {}).get("so_far"):
        # The stitch a clip run makes of the clips ready so far was not asked for as a render; the next one replaces it.
        return
    if project.get("final_path") and not any(v["state"]["final_path"] == project["final_path"] for v in versions):
        project["version_number"] = project.get("version_number", len(versions)) + 1
        versions.append({"id": uuid.uuid4().hex, "number": project["version_number"],
                         "created_at": when, "state": snapshot(project)})


def preserve_picture(project, target, base):
    # A deletion unlinks the original. Share one private copy across all snapshots.
    states = project.get("undo", []) + project.get("redo", []) + [
        v["state"] for v in project.get("versions", [])]
    backup = base / "history" / (uuid.uuid4().hex + target.suffix)
    for state in states:
        refs = [(state, "start_image"), (state, "end_image")]
        refs.extend((k, "path") for k in (state.get("plan") or {}).get("keyframes", []))
        # A stored clip remembers the pictures it was made from by path; those follow the picture too.
        for seg in (state.get("plan") or {}).get("segments", []):
            for made in [seg.get("made_from"), seg.get("shares")] + [v.get("made_from") for v in seg.get("versions") or []]:
                if isinstance(made, dict):
                    refs.extend((made, field) for field in ("start", "end"))
        _move_refs(refs, target, backup)
    # The take itself no longer shows the picture, but its clips may have been made from it.
    live = []
    for seg in (project.get("plan") or {}).get("segments", []):
        for made in [seg.get("made_from"), seg.get("shares")] + [v.get("made_from") for v in seg.get("versions") or []]:
            if isinstance(made, dict):
                live.extend((made, field) for field in ("start", "end"))
    _move_refs(live, target, backup)


def _move_refs(refs, target, backup):
    for obj, field in refs:
        if obj.get(field) and Path(obj[field]).resolve() == target:
            if not backup.exists():
                backup.parent.mkdir(exist_ok=True)
                shutil.copyfile(target, backup)
            obj[field] = str(backup)


CLIP_FIELDS = ("path", "made_from", "made_at", "render_s", "seed", "versions", "error")


def _clips_by_row(project):
    """What each clip row of a clip-by-clip take holds now, by row id."""
    return {seg["id"]: {key: seg.get(key) for key in CLIP_FIELDS}
            for seg in (project.get("plan") or {}).get("segments", []) if seg.get("id")}


def change(pid, action, version=None):
    from backend.services import long_shot as shot
    with shot._locked(pid):
        project = shot.current(pid)
        if project["status"] == "running":
            raise shot.LongShotError("a stage is running")
        if action in ("undo", "redo") and project.get(action):
            opposite = "redo" if action == "undo" else "undo"
            project.setdefault(opposite, []).append(snapshot(project))
            state = project[action].pop()
        elif action in ("restore", "delete"):
            versions = project.get("versions", [])
            item = next((v for v in versions if v["id"] == version), None)
            if not item:
                raise shot.LongShotError("unknown render")
            state = item["state"]
            if action == "delete":
                if state["final_path"] == project.get("final_path"):
                    raise shot.LongShotError("restore another render first")
                versions.remove(item)
                files = {state.get("final_path"), state.get("raw_path")} - {None}
                for obj in [project] + [v["state"] for v in versions]:
                    files.difference_update((obj.get("final_path"), obj.get("raw_path")))
                for edit in project.get("undo", []) + project.get("redo", []):
                    if edit.get("final_path") in files:
                        edit.update(final_path=None, raw_path=None, render=None, seams=None, final_stale=False)
                shot.save(project)
                base = shot.project_dir(pid).resolve()
                for name in files:
                    path = Path(name).resolve()
                    if base in path.parents and path.suffix == ".mp4":
                        path.unlink(missing_ok=True)
                return project
            record(project)
        else:
            raise shot.LongShotError("no such history action available")
        if state.get("final_path") and not Path(state["final_path"]).is_file():
            raise shot.LongShotError("render file is missing")
        for key in (state.get("plan") or {}).get("keyframes", []):
            if key.get("status") == "done" and key.get("path") and not Path(key["path"]).is_file():
                raise shot.LongShotError("A saved keyframe picture is missing")
        made = _clips_by_row(project) if shot.is_clips(project) and action in ("undo", "redo", "restore") else {}
        stitch = {key: project.get(key) for key in shot.STITCH_FIELDS} if made else {}
        project.update(deepcopy(state))
        if made:
            # Undo takes back edits, not renders: each row that is still in the take
            # keeps the clip and versions it has now, and the take keeps its stitch.
            for seg in (project.get("plan") or {}).get("segments", []):
                if seg.get("id") in made:
                    seg.update(deepcopy(made[seg["id"]]))
            project.update(stitch)
        done = project.get("final_path") and not project.get("final_stale")
        project.update(status="done" if done else "planned", error=None, stage=None, task_id=None)
        if shot.is_clips(project):
            shot._settle_clips(project)
            keys = (project.get("plan") or {}).get("keyframes") or []
            if not done and keys and all(shot._carries([k]) or (k.get("status") == "done" and k.get("path")) for k in keys):
                project["status"] = "keyframes_ready"
        return shot.save(project)
