"""CLI input errors should be actionable and safe to consume from a script."""
import json

import pytest

from convert_flower.__main__ import main
from convert_flower import petals


@pytest.mark.parametrize("tokens, expected", [
    (["to"], "key=value"),
    (["=wav"], "key=value"),
    (["to=wav", "to=aac"], "duplicate"),
    (["too=wav"], "to"),
    (["path=replacement.wav"], "path"),
])
def test_bad_options_never_start_a_conversion(tokens, expected, capsys, monkeypatch):
    def unexpected(*args):
        pytest.fail("conversion started despite an invalid option")

    monkeypatch.setattr(petals, "run", unexpected)
    assert main(["audio", "convert", "demo.wav", *tokens]) == 1
    captured = capsys.readouterr()
    assert not captured.err
    error = json.loads(captured.out)
    assert error["status"] == "problem"
    assert expected in error["problem"].lower()


def test_preserve_equals_and_spaces_in_values(monkeypatch, capsys):
    def record(petal, action, path, options):
        assert options == {"text": "mix = take 3"}
        return {"status": "completed"}

    monkeypatch.setattr(petals, "run", record)
    assert main(["images", "watermark", "cover.png", "text=mix = take 3"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


@pytest.mark.parametrize("command", [
    ["video", "rotate", "clip.mp4", "degrees=sideways"],
    ["video", "subtitle_shift", "song.srt", "shift=--1"],
    ["audio", "checked_export", "song.wav", "rate=forty"],
])
def test_invalid_numeric_argument(command, capsys):
    assert main(command) == 1
    error = json.loads(capsys.readouterr().out)
    assert command[-1].split("=")[0] in error["problem"]
