"""Muted terminal playback using a bounded RGB pipe from FFmpeg."""

import json
import os
import select
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

FPS = 12
RAMP = " .:-=+*#%@"
LOCAL = ["-v", "error", "-protocol_whitelist", "file"]


def probe(path: Path):
    try:
        result = subprocess.run(
            ["ffprobe", *LOCAL, "-select_streams", "V:0", "-show_entries",
             "stream=width,height,sample_aspect_ratio:stream_side_data=rotation:format=duration",
             "-of", "json", str(path)],
            capture_output=True, timeout=10, check=True,
        )
        info = json.loads(result.stdout)
        stream = info["streams"][0]
        sar = stream.get("sample_aspect_ratio", "1:1")
        ratio = Fraction(stream["width"], stream["height"])
        if sar not in ("N/A", "0:1"):
            ratio *= Fraction(sar.replace(":", "/"))
        for side in stream.get("side_data_list", []):
            if side.get("rotation", 0) % 180 == 90:
                ratio = 1 / ratio
        duration = info.get("format", {}).get("duration")
        if ratio <= 0:
            raise ValueError
        return float(ratio), int(float(duration)) if duration else None
    except (subprocess.SubprocessError, KeyError, IndexError, ValueError, ZeroDivisionError) as exc:
        raise ValueError("Could not read a video stream from this file.") from exc


def fit(columns, lines, ratio):
    # Two square samples per character cell. Leave room for controls and wrapping.
    width, rows = min(columns - 1, 200), min(lines - 1, 80)
    if width < 2 or rows < 1:
        raise ValueError("Terminal too small for playback.")
    return min(width, max(1, round(rows * 2 * ratio))), min(rows, max(1, round(width / ratio / 2)))


def render(rgb, width, ascii_mode):
    stride = width * 3
    for start in range(0, len(rgb), stride * 2):
        row = []
        previous = None
        for i in range(start, start + stride, 3):
            r, g, b = rgb[i:i + 3]
            x, y, z = rgb[i + stride:i + stride + 3]
            if ascii_mode:
                light = 3 * (r + x) + 6 * (g + y) + b + z
                row.append(RAMP[light * len(RAMP) // 5120])
            else:
                colors = (r, g, b, x, y, z)
                if colors != previous:
                    row.append(f"\033[38;2;{r};{g};{b};48;2;{x};{y};{z}m")
                    previous = colors
                row.append("▀")
        yield "".join(row) + ("" if ascii_mode else "\033[0m")


@contextmanager
def screen():
    import termios
    import tty

    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        print("\033[?1049h\033[?25l", end="", flush=True)
        yield fd
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, original)
        print("\033[0m\033[?25h\033[?1049l", end="", flush=True)


@contextmanager
def decoder(path, position, width, rows):
    args = ["ffmpeg", "-nostdin", *LOCAL, "-ss", str(position), "-i", str(path),
            "-map", "0:V:0", "-vf", f"fps={FPS},scale={width}:{rows * 2}",
            "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.kill()


def stamp(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes:02}:{seconds:02}"


@dataclass
class Playback:
    duration: int | None
    ascii_mode: bool
    index: int = 0
    paused: bool = False

    @property
    def position(self):
        return self.index / FPS

    def footer(self, size):
        elapsed = stamp(self.position)
        if self.duration is not None:
            elapsed += " / " + stamp(self.duration)
        state = "Paused" if self.paused else "Muted"
        text = f"{state}  {elapsed}   Space pause/resume   q/Esc quit"
        return f"\033[{size.lines};1H" + text[:size.columns - 1]


def play_segment(fd, proc, size, width, rows, playback):
    """Handle one fixed viewport until quit, resize or EOF.

    Only read a frame when due. The pipe provides backpressure while paused.
    """
    left = (size.columns - width) // 2 + 1
    top = (size.lines - rows - 1) // 2 + 1
    frame = bytearray()
    length = width * rows * 6
    deadline = None
    print("\033[2J", end="", flush=True)
    while size == os.get_terminal_size():
        delay = 0 if deadline is None else deadline - time.monotonic()
        read_frame = deadline is None or (not playback.paused and delay <= 0)
        ready, _, _ = select.select(
            [fd, proc.stdout] if read_frame else [fd], [], [],
            0.1 if read_frame or playback.paused else min(delay, 0.1),
        )
        if fd in ready:
            key = os.read(fd, 1)
            if key in (b"", b"q", b"Q", b"\x1b"):
                return "quit"
            if key == b" ":
                playback.paused = not playback.paused
                print(playback.footer(size), end="", flush=True)
                if deadline is not None:
                    deadline = time.monotonic() + 1 / FPS
            continue
        if proc.stdout not in ready:
            continue
        chunk = os.read(proc.stdout.fileno(), length - len(frame))
        if not chunk:
            if frame or proc.wait() or (deadline is None and not playback.index):
                raise ValueError("FFmpeg could not decode a complete video frame.")
            return "eof"
        frame.extend(chunk)
        if len(frame) < length:
            continue
        if deadline is None:
            deadline = time.monotonic()
        deadline += 1 / FPS
        # Discard late frames instead of stretching playback on slow terminals.
        if deadline > time.monotonic():
            lines = render(frame, width, playback.ascii_mode)
            picture = "".join(f"\033[{top+i};{left}H{line}" for i, line in enumerate(lines))
            print(picture + playback.footer(size), end="", flush=True)
        playback.index += 1
        frame.clear()
    return "resize"


def preview(path: Path, loop=False, ascii_mode=False):
    if os.name != "posix" or not sys.stdin.isatty() or not sys.stdout.isatty() or os.getenv("TERM") == "dumb":
        raise ValueError("Playback requires an interactive POSIX terminal.")
    path = path.resolve()
    if not path.is_file():
        raise ValueError("Choose an existing local video file.")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise ValueError(f"Install FFmpeg with {tool} on PATH.")
    ascii_mode = ascii_mode or bool(os.getenv("NO_COLOR")) or sys.stdout.encoding.lower() != "utf-8"
    ratio, duration = probe(path)
    playback = Playback(duration, ascii_mode)
    with screen() as fd:
        while True:
            size = os.get_terminal_size()
            width, rows = fit(*size, ratio)
            with decoder(path, playback.position, width, rows) as proc:
                event = play_segment(fd, proc, size, width, rows, playback)
            if event == "quit" or (event == "eof" and not loop):
                return
            if event == "eof":
                playback.index = 0
            elif playback.paused and playback.index:
                # Seek back to the displayed frame when resizing during pause.
                playback.index -= 1
