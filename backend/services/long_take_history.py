"""Local edit history and completed renders. Media paths are write-once."""
from copy import deepcopy
from pathlib import Path
import shutil
import uuid

FIELDS = ("brief", "title", "style", "duration_s", "layout", "settings", "plan",
          "start_image", "end_image", "final_path", "raw_path", "final_stale", "render", "seams")
LIMIT = 30


def snapshot(project):
    return deepcopy({k: project.get(k) for k in FIELDS})


def record(project):
    project.setdefault("undo", []).append(snapshot(project))
    project["undo"] = project["undo"][-LIMIT:]
    project["redo"] = []


def remember_render(project, when):
    versions = project.setdefault("versions", [])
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
        for obj, field in refs:
            if obj.get(field) and Path(obj[field]).resolve() == target:
                if not backup.exists():
                    backup.parent.mkdir(exist_ok=True)
                    shutil.copyfile(target, backup)
                obj[field] = str(backup)


def change(pid, action, version=None):
    from backend.services import long_shot as shot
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
    project.update(deepcopy(state))
    done = project.get("final_path") and not project.get("final_stale")
    project.update(status="done" if done else "planned", error=None, stage=None, task_id=None)
    if shot.is_clips(project):
        shot._settle_clips(project)
        keys = (project.get("plan") or {}).get("keyframes") or []
        if not done and keys and all(k.get("status") == "done" and k.get("path") for k in keys):
            project["status"] = "keyframes_ready"
    return shot.save(project)
