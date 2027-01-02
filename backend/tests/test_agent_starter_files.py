"""Every agent desktop comes with the files in scripts/agent_starter_files."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STARTER = ROOT / "scripts" / "agent_starter_files"
SCRIPT = ROOT / "scripts" / "start_agent_display.sh"


def _seed(desktop: Path) -> None:
    """Run the script's own seed_agent_desktop against an empty desktop folder."""
    desktop.mkdir(parents=True, exist_ok=True)
    body = SCRIPT.read_text(encoding="utf-8")
    start = body.index("seed_agent_desktop() {")
    function = body[start:body.index("\n}\n", start) + 3]
    env = {**os.environ, "GUAARDVARK_ROOT": str(ROOT), "AGENT_DESKTOP_DIR": str(desktop),
           "AGENT_FIREFOX_LAUNCHER": "/bin/true"}
    stub = "gio() { :; }\n"
    subprocess.run(["bash", "-c", stub + function + "seed_agent_desktop"], env=env, check=True, timeout=30)


def test_a_new_desktop_gets_every_starter_file(tmp_path):
    desktop = tmp_path / "agent desktop"
    _seed(desktop)
    shipped = [p.relative_to(STARTER) for p in STARTER.rglob("*") if p.is_file()]
    assert Path("Documents/agent-paint.png") in shipped
    for rel in shipped:
        assert (desktop / rel).read_bytes() == (STARTER / rel).read_bytes()


def test_a_changed_file_is_kept_and_a_missing_one_comes_back(tmp_path):
    desktop = tmp_path / "desktop"
    _seed(desktop)
    canvas = desktop / "Documents" / "agent-paint.png"
    canvas.write_bytes(b"painted")
    _seed(desktop)
    assert canvas.read_bytes() == b"painted"
    canvas.unlink()
    _seed(desktop)
    assert canvas.read_bytes() == (STARTER / "Documents" / "agent-paint.png").read_bytes()
