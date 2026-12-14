from pathlib import Path

import pytest

from convert_flower import video


@pytest.fixture
def captions(tmp_path):
    file = tmp_path / "demo.vtt"
    file.write_text("WEBVTT\n\n00:00.100 --> 00:01.100\nÉcoutez\nla boucle.\n", encoding="utf-8")
    return file


def shift(file, value):
    return video.run({"action": "subtitle_shift", "path": file, "shift": value})


@pytest.mark.parametrize("offset", ["-2", "-1.1", "0.0001", "--1"])
def test_refuses_empty_or_ineffective_results(captions, offset):
    before = captions.read_bytes()
    assert shift(captions, offset)["status"] == "problem"
    assert list(captions.parent.iterdir()) == [captions]
    assert captions.read_bytes() == before


@pytest.mark.parametrize("cue", [
    "00:02.000 --> 00:01.000\nReversed",
    "00:01.100 --> 00:01.100\nEmpty",
    "00:61.000 --> 00:62.000\nInvalid seconds",
    "00:02.000 --> 00:03.000",
    "broken --> 00:03.000\nMissing start",
])
def test_invalid_second_cue_cannot_disappear_silently(captions, cue):
    with captions.open("a", encoding="utf-8") as f:
        f.write("\n" + cue + "\n")
    result = video.run({"action": "subtitle_convert", "path": captions, "to": "srt"})
    assert result["status"] == "problem"
    assert list(captions.parent.iterdir()) == [captions]


def test_shift_reports_dropped_cues_and_clamps_crossing(captions):
    with captions.open("a", encoding="utf-8") as f:
        f.write("\n00:01.200 --> 00:03.002\nC’est prêt.\n")
    result = shift(captions, "-1.501")
    assert "Dropped 1 " in result["summary"]
    body = Path(result["outputs"][0]).read_text(encoding="utf-8")
    assert video.read_cues(body) == [(0, 1501, "C’est prêt.")]
