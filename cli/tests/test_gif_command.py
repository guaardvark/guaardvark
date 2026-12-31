"""`guaardvark gif`: what it sends to /api/video-gif/*, and what it leaves out."""
from unittest.mock import patch

from typer.testing import CliRunner

from llx.main import app

runner = CliRunner()


class _FakeClient:
    server_url = "http://localhost:5002"

    def __init__(self):
        self.posts = []
        self.gets = []

    def get(self, endpoint, **params):
        self.gets.append((endpoint, params))
        if endpoint == "/api/video-gif/probe":
            return {
                "filename": "clip.mp4",
                "document_id": 42,
                "source": {"width": 1280, "height": 720, "aspect": "16:9", "fps": 30, "duration": 12.0},
                "suggestion": {"width": 640, "height": 360, "fps": 12, "duration": 4.0, "start": 0.0,
                               "aspect": "original", "estimated_bytes": 2_000_000, "notes": ["short"]},
            }
        return {}

    def post(self, path, json=None, **kwargs):
        self.posts.append((path, json))
        if path == "/api/video-gif/convert":
            return {
                "id": 7,
                "filename": "clip.gif",
                "gif": {"size_bytes": 1_500_000, "width": 640, "height": 360,
                        "frames": 48, "fps": 12, "duration": 4.0, "start": 0.0, "aspect": "original"},
            }
        return {}


def _invoke(fake, *args):
    with patch("llx.commands.gif.get_client", return_value=fake), \
         patch("llx.commands.gif.get_global_server", return_value="http://localhost:5002"), \
         patch("llx.commands.gif.get_global_json", return_value=True):
        return runner.invoke(app, ["gif", *args, "--json"])


def test_gif_takes_a_document_id_or_a_file_name():
    fake = _FakeClient()
    result = _invoke(fake, "42")
    assert result.exit_code == 0, result.output
    path, body = fake.posts[0]
    assert path == "/api/video-gif/convert"
    assert body["document_id"] == 42
    assert "file" not in body

    fake = _FakeClient()
    result = _invoke(fake, "clip.mp4")
    assert result.exit_code == 0, result.output
    path, body = fake.posts[0]
    assert path == "/api/video-gif/convert"
    assert body["file"] == "clip.mp4"
    assert "document_id" not in body


def test_options_left_out_are_not_sent():
    fake = _FakeClient()
    result = _invoke(fake, "42")
    assert result.exit_code == 0, result.output
    _, body = fake.posts[0]
    assert body == {"document_id": 42, "loop": True}

    fake = _FakeClient()
    result = _invoke(fake, "42", "--fps", "12", "--width", "320", "--start", "2")
    assert result.exit_code == 0, result.output
    _, body = fake.posts[0]
    assert body == {"document_id": 42, "start": 2.0, "fps": 12, "width": 320, "loop": True}


def test_once_sends_loop_false():
    fake = _FakeClient()
    result = _invoke(fake, "42", "--once")
    assert result.exit_code == 0, result.output
    assert fake.posts[0][1]["loop"] is False


def test_suggest_probes_and_never_converts():
    fake = _FakeClient()
    result = _invoke(fake, "42", "--suggest")
    assert result.exit_code == 0, result.output
    assert fake.gets[0][0] == "/api/video-gif/probe"
    assert fake.gets[0][1] == {"document_id": 42}
    assert fake.posts == []


def test_a_bad_aspect_is_refused_before_anything_is_sent():
    fake = _FakeClient()
    result = _invoke(fake, "42", "--aspect", "2:1")
    assert result.exit_code != 0
    assert fake.posts == [] and fake.gets == []
