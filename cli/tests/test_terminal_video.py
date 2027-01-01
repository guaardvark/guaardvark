import json
import os
import select
import shutil
import subprocess
import sys
import time

import pytest
from typer.testing import CliRunner

from llx import terminal_video as video
from llx.main import app


def test_render_pairs_and_reuses_colors():
    red = bytes([255, 0, 0])
    blue = bytes([0, 0, 255])
    assert list(video.render(red * 2 + blue * 2, 2, False)) == [
        "\033[38;2;255;0;0;48;2;0;0;255m▀▀\033[0m"
    ]
    assert list(video.render((bytes(3) + b"\xff" * 3) * 2, 2, True)) == [" @"]


def test_layout():
    assert video.fit(81, 41, 2) == (80, 20)
    assert video.fit(81, 41, 0.5) == (40, 40)
    with pytest.raises(ValueError):
        video.fit(20, 1, 1)


@pytest.mark.parametrize("args", [["--json", "play"], ["play", "--json"], ["play"]])
def test_no_playback_in_pipes(args):
    result = CliRunner().invoke(app, [*args, "example.mp4"])
    assert result.exit_code == 1
    assert "\033" not in result.stdout
    if "--json" in args:
        assert json.loads(result.stdout)["error"]["code"] == "PLAYBACK_ERROR"
    else:
        assert "interactive" in result.stderr


@pytest.mark.skipif(os.name != "posix", reason="POSIX terminal controls")
def test_missing_tools(tmp_path, monkeypatch):
    clip = tmp_path / "local.mp4"
    clip.touch()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setattr(shutil, "which", lambda tool: None)
    with pytest.raises(ValueError, match="ffmpeg"):
        video.preview(clip)


@pytest.mark.skipif(os.name != "posix" or not all(map(shutil.which, ["ffmpeg", "ffprobe"])),
                    reason="requires FFmpeg and a POSIX pseudo-terminal")
def test_playback_controls(tmp_path):
    import pty
    import termios

    clip = tmp_path / "two words.mp4"
    clip.touch()
    with pytest.raises(ValueError, match="video stream"):
        video.probe(clip)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=white:size=64x32:rate=12", "-frames:v", "4",
                    "-c:v", "mpeg4", str(clip)], check=True)
    master, slave = pty.openpty()
    original = termios.tcgetattr(slave)
    termios.tcsetwinsize(slave, (15, 70))
    proc = subprocess.Popen(
        [sys.executable, "-m", "llx.main", "play", str(clip), "--ascii", "--loop"],
        stdin=slave, stdout=slave, stderr=slave, env=dict(os.environ, TERM="xterm"),
    )

    def until(marker):
        output = bytearray()
        end = time.monotonic() + 5
        while marker not in output and time.monotonic() < end:
            if select.select([master], [], [], 0.1)[0]:
                output.extend(os.read(master, 65536))
            elif proc.poll() is not None:
                break
        assert marker in output, output[-300:]
        return output

    try:
        assert b"@@@" in until(b"Muted")
        until(b"\033[2J")  # Next loop
        os.write(master, b" ")
        until(b"Paused")
        termios.tcsetwinsize(slave, (12, 60))
        until(b"\033[12;1HPaused")
        os.write(master, b" ")
        until(b"Muted")
        os.write(master, b"q")
        until(b"\033[?25h\033[?1049l")
        assert proc.wait(timeout=3) == 0
        assert termios.tcgetattr(slave) == original
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)
        os.close(slave)


def test_slash_play(monkeypatch):
    from llx.slash import SlashRouter

    calls = []
    monkeypatch.setattr(video, "preview", lambda *args: calls.append(args))
    SlashRouter({"server": None}).dispatch("/play movie.mp4 --loop")
    assert calls == [(video.Path("movie.mp4"), True, False)]
