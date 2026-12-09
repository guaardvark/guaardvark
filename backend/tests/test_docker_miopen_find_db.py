"""The ROCm image keeps MIOpen's kernel search results on the cache volume.

MIOpen writes them to $HOME/.config/miopen unless MIOPEN_USER_DB_PATH says
otherwise. That folder is not a volume, so every recreated container searched
again (260 s for the first 1024 px upscale on an RX 7900 XTX, 3 s once found).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE = "/root/.cache"


def _env(dockerfile: str, name: str) -> str:
    for line in dockerfile.splitlines():
        if line.startswith(f"ENV {name}="):
            return line.split("=", 1)[1].strip()
    raise AssertionError(f"{name} is not set in the image")


def test_the_image_puts_miopens_user_db_on_the_cache_volume():
    path = _env((ROOT / "docker" / "Dockerfile.backend").read_text(), "MIOPEN_USER_DB_PATH")
    assert path.startswith(CACHE + "/")


def test_compose_and_quadlet_keep_the_cache_volume():
    assert f":{CACHE}\n" in (ROOT / "docker-compose.yml").read_text()
    assert f"Volume=guaardvark-cache:{CACHE}\n" in (ROOT / "docker" / "quadlet" / "guaardvark-backend.container").read_text()
