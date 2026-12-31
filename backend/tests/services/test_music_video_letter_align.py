"""The aligner's bookkeeping and refusals. No test here loads the 0.63 GB model; the alignment
itself is proven on the real path, outside the unit tests."""
import io
import json

import pytest

from backend.services import music_video_lyrics as mvl


def test_letters_become_words():
    letters = [["t", 1.00, 1.02, 1.0], ["o", 1.20, 1.22, 0.8], ["|", 1.3, 1.3, 0.0],
               ["m", 1.50, 1.52, 0.1], ["e", 1.70, 1.72, 0.3]]
    assert mvl.words_from_letters(letters) == [["to", 1.00, 1.22, 0.9], ["me", 1.50, 1.72, 0.2]]
    assert mvl.words_from_letters([]) == []


def test_no_aligner_file_gives_none_and_a_reason(monkeypatch, tmp_path):
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "resolve_entry_dir", lambda entry: tmp_path)
    reason = mvl.aligner_unavailable_reason()
    assert reason and "not installed" in reason and "Manage Video Models" in reason
    assert mvl.letter_times(str(tmp_path / "vocals.wav"), [[0.0, 2.0, "count every stone"]]) is None


def test_a_weights_file_without_a_letter_head_is_refused(monkeypatch, tmp_path, capsys):
    torch = pytest.importorskip("torch")
    from safetensors.torch import save_file
    weights = tmp_path / "encoder_only.safetensors"
    save_file({"wav2vec2.feature_projection.projection.weight": torch.zeros(4, 4)}, str(weights))
    job = {"stem": str(tmp_path / "vocals.wav"), "weights": str(weights), "lines": [[0.0, 2.0, "count every stone"]]}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(job)))
    assert mvl._main(["align"]) == 3
    assert "letter head" in json.loads(capsys.readouterr().out)["error"]


def test_an_unknown_command_is_an_error():
    assert mvl._main(["transcribe"]) == 2
