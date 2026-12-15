"""FfmpegRunner's film mix: each stem levelled, summed without scaling, the
whole film brought to the speech target under the limiter."""
from backend.services.swarm import clients
from fractions import Fraction
from pathlib import Path

from backend.services.swarm.clients import (
    FILM_CRF, FILM_MUSIC_LUFS, FILM_PEAK_LIMIT, FILM_SPEECH_COMPRESSOR, FILM_SPEECH_LUFS,
    FfmpegRunner, _gain_db, film_frame_rate,
)


def test_gain_brings_a_stem_to_its_target():
    assert _gain_db(-19.0, FILM_SPEECH_LUFS) == 3.0
    assert _gain_db(-14.0, FILM_MUSIC_LUFS) == -11.0


def test_gain_leaves_silent_or_unmeasured_stems_alone():
    assert _gain_db(None, FILM_SPEECH_LUFS) == 0.0
    assert _gain_db(-70.0, FILM_SPEECH_LUFS) == 0.0


def test_gain_is_clamped():
    assert _gain_db(-55.0, FILM_SPEECH_LUFS) == clients._MAX_GAIN_DB


def _runner(monkeypatch, loudness):
    runner = FfmpegRunner()
    calls = []
    monkeypatch.setattr(runner, "_run", lambda args: calls.append(args))
    monkeypatch.setattr(runner, "probe_duration", lambda path: 3.0)
    monkeypatch.setattr(runner, "probe_video", lambda path: None)
    measured = []

    def measure(path, pre_filter=None):
        measured.append((path, pre_filter))
        return loudness(path)

    monkeypatch.setattr(runner, "measure_loudness", measure)
    return runner, calls, measured


def test_mix_levels_each_stem_and_sums_them(monkeypatch, tmp_path):
    levels = {"vo1.wav": -19.0, "score.wav": -14.0, "_mixed_raw.wav": -17.0}
    runner, calls, measured = _runner(
        monkeypatch, lambda path: next(v for k, v in levels.items() if path.endswith(k)))

    runner.concat_with_audio(
        video_clips=["a.mp4", "b.mp4"], voiceovers=["vo1.wav", None],
        music_track="score.wav", output_path=str(tmp_path / "final.mp4"),
    )

    concat, mix, master, mux = calls
    graph = mix[mix.index("-filter_complex") + 1]
    assert f"[0:a]{FILM_SPEECH_COMPRESSOR},volume=3.00dB,adelay=0|0[a0]" in graph
    assert "[1:a]volume=-11.00dB,atrim=0:6.000[a1]" in graph
    assert "normalize=0" in graph
    assert "apad=whole_dur=6.000,atrim=0:6.000[aout]" in graph
    assert ("vo1.wav", FILM_SPEECH_COMPRESSOR) in measured

    af = master[master.index("-af") + 1]
    assert af == f"volume=1.00dB,alimiter=limit={FILM_PEAK_LIMIT}:level=0:latency=1"
    assert mux[-1].endswith("final.mp4")


def test_mix_keeps_an_unmeasurable_stem_at_its_own_level(monkeypatch, tmp_path):
    runner, calls, _ = _runner(monkeypatch, lambda path: None)

    runner.concat_with_audio(
        video_clips=["a.mp4"], voiceovers=["vo1.wav"],
        music_track=None, output_path=str(tmp_path / "final.mp4"),
    )

    _, mix, master, _ = calls
    graph = mix[mix.index("-filter_complex") + 1]
    assert "volume=0.00dB" in graph
    assert master[master.index("-af") + 1].startswith("volume=0.00dB,")


# --- the picture: one frame rate and size before the join ---------------------

def test_film_rate_is_the_one_most_footage_fits_evenly():
    # Talking shots (16 fps x2) beside Wan 5B shots (24 fps x2): neither rate
    # divides the other, so the film takes the rate of the larger share.
    assert film_frame_rate([(Fraction(48), 20.0), (Fraction(32), 6.0)]) == 48
    assert film_frame_rate([(Fraction(48), 6.0), (Fraction(32), 20.0)]) == 32


def test_film_rate_prefers_the_higher_of_rates_that_fit_everything():
    # 24 fps frames shown twice and 16 fps frames shown three times sit evenly in 48.
    assert film_frame_rate([(Fraction(24), 20.0), (Fraction(48), 6.0)]) == 48
    assert film_frame_rate([(Fraction(16), 20.0), (Fraction(48), 6.0)]) == 48
    assert film_frame_rate([(Fraction(32), 5.0)]) == 32
    assert film_frame_rate([]) is None


def _picture(monkeypatch, facts):
    runner = FfmpegRunner()
    monkeypatch.setattr(runner, "probe_video", lambda path: facts[path])
    return runner._picture_graph(list(facts))


def _shot(rate, width=832, height=480, seconds=4.0):
    return {"rate": Fraction(rate), "width": width, "height": height, "seconds": seconds}


def test_picture_graph_brings_every_shot_to_one_rate_and_format(monkeypatch):
    graph = _picture(monkeypatch, {"a.mp4": _shot(48), "b.mp4": _shot(48), "talk.mp4": _shot(32, seconds=2.0)})
    assert "[0:v:0]fps=48,setsar=1,format=yuv420p[v0]" in graph
    assert "[2:v:0]fps=48,setsar=1,format=yuv420p[v2]" in graph
    assert graph.endswith("[v0][v1][v2]concat=n=3:v=1:a=0[v]")


def test_picture_graph_keeps_every_nth_frame_of_a_faster_shot(monkeypatch):
    # Two 24 fps shots and an unreadable one beside a short 96 fps shot.
    facts = {"a.mp4": _shot(24), "b.mp4": _shot(24), "fast.mp4": _shot(96, seconds=1.0)}
    runner = FfmpegRunner()
    monkeypatch.setattr(runner, "probe_video", lambda path: facts.get(path))
    graph = runner._picture_graph([*facts, "unread.mp4"])
    assert "[2:v:0]select='not(mod(n\\,2))',fps=48," in graph
    assert "[0:v:0]fps=48,setsar=1" in graph
    # A shot that could not be read is still brought to the film's rate and size.
    assert "[3:v:0]fps=48,scale=832:480:force_original_aspect_ratio=decrease,pad=832:480:(ow-iw)/2:(oh-ih)/2," in graph


def test_picture_graph_fits_a_shot_of_another_size(monkeypatch):
    graph = _picture(monkeypatch, {"a.mp4": _shot(48), "b.mp4": _shot(48, 640, 480, seconds=1.0)})
    assert "scale=" not in graph.split(";")[0]
    assert "[1:v:0]fps=48,scale=832:480:force_original_aspect_ratio=decrease,pad=832:480:(ow-iw)/2:(oh-ih)/2," in graph


def test_picture_graph_is_the_plain_join_when_no_shot_can_be_read(monkeypatch):
    runner = FfmpegRunner()
    monkeypatch.setattr(runner, "probe_video", lambda path: None)
    assert runner._picture_graph(["a.mp4", "b.mp4"]) == "[0:v:0][1:v:0]concat=n=2:v=1:a=0[v]"


def test_the_picture_is_encoded_at_the_film_quality(monkeypatch, tmp_path):
    runner, calls, _ = _runner(monkeypatch, lambda path: None)

    def run(args):
        calls.append(args)
        Path(args[-1]).write_bytes(b"x")  # with no sound the joined picture is moved into place
    monkeypatch.setattr(runner, "_run", run)
    runner.concat_with_audio(video_clips=["a.mp4"], voiceovers=[None], music_track=None,
                             output_path=str(tmp_path / "final.mp4"))
    assert calls[0][calls[0].index("-crf") + 1] == str(FILM_CRF)

