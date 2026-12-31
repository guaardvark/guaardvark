"""Video packages: a zip with ``video.json`` and its pictures, clips and music, read into a plan and written from one.

The format is video-package.schema.json, beside this file. A package only says what a
video contains. It is treated as coming from a stranger: it carries no code, nothing in
it is fetched from an address, and everything is checked before any of it is kept.
"""

from __future__ import annotations

import functools
import io
import json
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageOps

from backend.utils.path_guard import contained

FORMAT = "video-package"
VERSION = 1
# Features only VarkVid has go under this name in ``extensions``.
OWN = "guaardvark"

MAX_FILES = 500
MAX_FILE_BYTES = 200 << 20
MAX_ALL_BYTES = 500 << 20
MAX_PIXELS = 60_000_000
PICTURES = {".jpg", ".jpeg", ".png", ".webp"}
CLIPS = {".mp4", ".webm", ".mov", ".mkv"}
SOUNDS = {".mp3", ".wav", ".flac", ".ogg", ".m4a"}
ALLOWED = PICTURES | CLIPS | SOUNDS | {".json", ".md", ".txt"}

LAYOUT_TO_TEMPLATE = {"picture": "still"}
TEMPLATE_TO_LAYOUT = {"still": "picture"}
MEDIA_FIELD = {"still": "picture", "clip": "clip", "machine": "picture"}
# Shot fields that read the same in a package and a plan.
SAME = ("heading", "items", "value", "label", "bars", "kicker", "attribution", "action", "highlight", "hold")
MACHINE_FIELDS = ("parts", "view", "flow", "cores", "names")


class PackageRefused(ValueError):
    """A package that cannot be used, with a reason the person who made it can act on."""


@functools.lru_cache(maxsize=1)
def schema() -> Dict:
    return json.loads(Path(__file__).with_name("video-package.schema.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- reading


def _unpack(source, folder: Path) -> None:
    """Copy the zip's files into ``folder``, counting what comes out rather than what the zip says."""
    try:
        archive = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError) as e:
        raise PackageRefused("This file is not a zip.") from e
    with archive:
        entries = [i for i in archive.infolist()
                   if not i.is_dir() and not i.filename.startswith("__MACOSX/")
                   and PurePosixPath(i.filename).name not in (".DS_Store", "Thumbs.db")]
        if len(entries) > MAX_FILES:
            raise PackageRefused(f"The package holds {len(entries)} files; the most is {MAX_FILES}.")
        for entry in entries:
            name = entry.filename
            if name.startswith("/") or "\\" in name or ":" in name or "\0" in name or ".." in name.split("/"):
                raise PackageRefused(f'"{name}" points outside the package.')
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise PackageRefused(f'"{name}" is a link, not a file.')
            if entry.flag_bits & 0x1:
                raise PackageRefused("The zip has a password. Make it without one.")
            if PurePosixPath(name).suffix.lower() not in ALLOWED:
                raise PackageRefused(f'"{name}" is a kind of file a package cannot carry. '
                                     "It may hold pictures, clips, sound and text.")
        total = 0
        for entry in entries:
            target = contained(folder, entry.filename)
            size = 0
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as packed, open(target, "wb") as out:
                    while block := packed.read(1 << 20):
                        size += len(block)
                        total += len(block)
                        if size > MAX_FILE_BYTES or total > MAX_ALL_BYTES:
                            raise PackageRefused(f'"{entry.filename}" unpacks to more than a package may hold.')
                        out.write(block)
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError) as e:
                raise PackageRefused(f'"{entry.filename}" could not be unpacked.') from e


def _where(path: List[Any]) -> str:
    """A place in video.json as a person counts it."""
    parts = []
    for i, step in enumerate(path):
        if step == "shots" and i + 1 < len(path):
            continue
        parts.append(f"Shot {step + 1}" if i and path[i - 1] == "shots" else
                     f"line {step + 1}" if isinstance(step, int) else f'"{step}"')
    return ", ".join(parts)


def _check(doc: Any) -> Dict:
    from jsonschema import Draft202012Validator

    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise PackageRefused(f'video.json is not a video package. It has to say "format": "{FORMAT}".')
    if doc.get("version") != VERSION:
        raise PackageRefused(f"This package is version {doc.get('version')}; this Guaardvark reads version {VERSION}.")
    if not doc.get("shots") and not doc.get("prompt"):
        raise PackageRefused('video.json needs "shots", or a "prompt" to write them from.')
    found = sorted(Draft202012Validator(schema()).iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    if found:
        error = found[0]
        where = _where(list(error.absolute_path))
        raise PackageRefused(f"{where}: {error.message[:200]}" if where else error.message[:200])
    return doc


def _named(doc: Dict) -> List[Tuple[str, str, set]]:
    """Every file ``doc`` asks for as (where, name, kinds it may be)."""
    out = []

    def media(where: str, value, kinds: set) -> None:
        for name in ([value] if isinstance(value, str) else (value or {}).values()):
            out.append((where, name, kinds))

    for number, shot in enumerate(doc.get("shots") or [], 1):
        media(f"Shot {number}", shot.get("picture"), PICTURES)
        media(f"Shot {number}", shot.get("clip"), CLIPS)
    media("The banner", (doc.get("banner") or {}).get("picture"), PICTURES)
    if doc.get("music") not in (None, "auto", "none"):
        out.append(("The music", doc["music"], SOUNDS))
    return out


def _usable(path: Path, kinds: set) -> bool:
    """Whether the file is what its name says, by opening it."""
    if kinds is PICTURES:
        try:
            with Image.open(path) as picture:
                if picture.width * picture.height > MAX_PIXELS:
                    return False
                picture.load()
            return True
        except Exception:  # noqa: BLE001 - Pillow raises many kinds for a damaged picture
            return False
    stream = "v:0" if kinds is CLIPS else "a:0"
    probe = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", stream,
                            "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True, timeout=30)
    return probe.returncode == 0 and bool(probe.stdout.strip())


def unpack(source, folder: Path) -> Dict:
    """Check a package and unpack it into ``folder``; returns its ``video.json``. Raises PackageRefused."""
    _unpack(source, folder)
    top = folder / "video.json"
    if not top.is_file():
        # Zipping a folder rather than its contents is the usual slip; it reads the same.
        inner = [p for p in folder.iterdir() if p.is_dir()]
        if len(inner) == 1 and (inner[0] / "video.json").is_file():
            for item in list(inner[0].iterdir()):
                shutil.move(str(item), str(folder / item.name))
        else:
            raise PackageRefused("There is no video.json at the top of the zip.")
    try:
        doc = _check(json.loads(top.read_text(encoding="utf-8-sig")))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise PackageRefused(f"video.json could not be read: {e}") from e
    for where, name, kinds in _named(doc):
        path = contained(folder, name)
        if not path.is_file():
            raise PackageRefused(f'{where} asks for "{name}", which is not in the package.')
        if path.suffix.lower() not in kinds or not _usable(path, kinds):
            raise PackageRefused(f'{where}: "{name}" is damaged, too large, or not the right kind of file.')
    return doc


def to_plan(doc: Dict, folder: Path, keep: Callable[[Path], Dict]) -> Dict:
    """The plan a script package describes. ``keep`` stores a file and returns ``{id, kind, url}``."""
    kept: Dict[str, Dict] = {}

    def stored(name: str) -> Dict:
        if name not in kept:
            kept[name] = keep(contained(folder, name))
        return kept[name]

    def media(value, holder: Dict, shown: bool = True) -> None:
        wide, tall = (value, None) if isinstance(value, str) else (value.get("wide"), value.get("tall"))
        first = stored(wide or tall)
        holder["media"] = first["id"]
        if shown:
            holder.update(media_url=first["url"], media_kind=first["kind"])
        if wide and tall and tall != wide:
            holder["media_tall"] = stored(tall)["id"]

    shots = []
    for item in doc["shots"]:
        template = LAYOUT_TO_TEMPLATE.get(item["layout"], item["layout"])
        shot: Dict[str, Any] = {"template": template, "narration": item["say"].strip(), "highlight": []}
        shot.update({name: item[name] for name in SAME if item.get(name) not in (None, "")})
        for side in ("left", "right"):
            if template == "compare" and item.get(side):
                shot[f"{side}_title"], shot[f"{side}_items"] = item[side]["title"], item[side]["items"]
        if template == "machine":
            own = (item.get("extensions") or {}).get(OWN) or {}
            shot.update({name: own[name] for name in MACHINE_FIELDS if isinstance(own, dict) and name in own})
        file = item.get(MEDIA_FIELD.get(template, ""))
        if file:
            media(file, shot)
        shots.append(shot)
    planned = {"title": doc["title"], "summary": doc.get("summary") or "", "shots": shots, "notes": []}
    if doc.get("say_as"):
        planned["say_as"] = doc["say_as"]
    if doc.get("banner"):
        planned["banner"] = {side: doc["banner"][side] for side in ("left", "right") if doc["banner"].get(side)}
        if doc["banner"].get("picture"):
            media(doc["banner"]["picture"], planned["banner"], shown=False)
    return planned


# ---------------------------------------------------------------- writing


def _clean_picture(path: Path) -> Optional[bytes]:
    """The picture without what a camera wrote into it (place, owner, device), or None when there is nothing to take out."""
    with Image.open(path) as source:
        if not source.getexif() and not {"exif", "xmp", "comment", "XML:com.adobe.xmp"} & set(source.info):
            return None
        picture = ImageOps.exif_transpose(source)
        out = io.BytesIO()
        kind = source.format or "PNG"
        profile = source.info.get("icc_profile")
        picture.info = {}
        picture.save(out, kind, **({"quality": 95} if kind in ("JPEG", "WEBP") else {}),
                     **({"icc_profile": profile} if profile else {}))
        return out.getvalue()


def write(planned: Dict, target: Path, *, shapes: List[str], voice_id: Optional[str], cast: Dict[str, str],
          say_as: Dict[str, str], music: str, find: Callable[[str], Optional[Path]], made_with: str) -> None:
    """Write ``planned`` as a package. ``music`` is auto, none or a sound file's path; ``find`` gives a stored file.

    A saved voice is a recording of a person, so it is never named; the package says one was used.
    """
    files: Dict[str, Path] = {}

    def packed(path: Path, stem: str) -> str:
        for name, known in files.items():
            if known == path:
                return name
        name = f"assets/{stem}{path.suffix.lower()}"
        files[name] = path
        return name

    def media(holder: Dict, stem: str):
        wide, tall = (find(str(holder[k])) if holder.get(k) else None for k in ("media", "media_tall"))
        if wide and tall:
            return {"wide": packed(wide, f"{stem}-wide"), "tall": packed(tall, f"{stem}-tall")}
        return packed(wide or tall, stem) if wide or tall else None

    def spoken_by(who: Optional[str]) -> Dict:
        if not who:
            return {}
        if who.startswith("clone:"):
            return {"like": "a saved voice of the person who made this"}
        return {"prefer": [who]}

    shots = []
    for number, shot in enumerate(planned["shots"], 1):
        template = shot.get("template")
        item: Dict[str, Any] = {"layout": TEMPLATE_TO_LAYOUT.get(template, template),
                                "say": str(shot.get("narration") or "").strip()}
        item.update({name: shot[name] for name in SAME if shot.get(name) not in (None, "", [], 0)})
        if template == "compare":
            for side in ("left", "right"):
                item[side] = {"title": shot.get(f"{side}_title") or "", "items": shot.get(f"{side}_items") or []}
        if template == "machine":
            item["extensions"] = {OWN: {name: shot[name] for name in MACHINE_FIELDS if name in shot}}
        if template in MEDIA_FIELD:
            file = media(shot, f"shot-{number:02d}")
            if file:
                item[MEDIA_FIELD[template]] = file
        shots.append(item)
    doc: Dict[str, Any] = {"format": FORMAT, "version": VERSION, "title": str(planned.get("title") or "Video")[:120]}
    if planned.get("summary"):
        doc["summary"] = str(planned["summary"])[:600]
    doc.update(made_with=made_with, shapes=shapes, style=planned.get("look") or "")
    doc["music"] = music if music in ("auto", "none") else packed(Path(music), "music")
    if spoken_by(voice_id):
        doc["voice"] = spoken_by(voice_id)
    if cast:
        doc["cast"] = {name: spoken_by(who) for name, who in cast.items()}
    if say_as:
        doc["say_as"] = say_as
    banner = planned.get("banner") if isinstance(planned.get("banner"), dict) else {}
    shown = {side: str(banner[side])[:40] for side in ("left", "right") if banner.get(side)}
    picture = media(banner, "banner")
    if picture:
        shown = {"picture": picture}
    if shown:
        doc["banner"] = shown
    if any(s["layout"] == "machine" for s in shots):
        doc["requires"] = [f"{OWN}:machine"]
    doc["shots"] = shots
    _check(doc)
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("video.json", json.dumps(doc, indent=2, ensure_ascii=False) + "\n", zipfile.ZIP_DEFLATED)
        for name, path in files.items():
            cleaned = _clean_picture(path) if path.suffix.lower() in PICTURES else None
            if cleaned is not None:
                archive.writestr(name, cleaned, zipfile.ZIP_STORED)
            else:
                archive.write(path, name, zipfile.ZIP_STORED)


def file_name(title: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:60] or "video") + ".video.zip"


def scratch(root: Path) -> tempfile.TemporaryDirectory:
    """A folder for one package, on the disk the media is kept on, gone when done."""
    root.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix="package-", dir=root)
