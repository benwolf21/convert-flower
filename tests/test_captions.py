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


def test_shift_preserves_webvtt_layout_and_cue_identity(tmp_path):
    source = tmp_path / "training.vtt"
    text = """WEBVTT Onboarding

STYLE
::cue(.warning) { color: yellow; }

REGION
id:desk
width:60%

NOTE Translator review

intro
00:00.100 --> 00:00.900 line:10%
Welcome

NOTE Keep the next caption above the controls

step-02
00:01.500 --> 00:04.000 line:15% position:20% align:start
<v Lia><c.warning>Vérifiez</c> le numéro.
Puis confirmez.

step-03
00:04.500 --> 00:06.000 region:desk
Ready
"""
    source.write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig"))
    before = source.read_bytes()
    result = shift(source, "-1")
    assert result["status"] == "completed", result
    output = Path(result["outputs"][0]).read_text(encoding="utf-8")
    expected = text.replace("intro\n00:00.100 --> 00:00.900 line:10%\nWelcome\n\n", "")
    expected = expected.replace("00:01.500 --> 00:04.000", "00:00:00.500 --> 00:00:03.000")
    expected = expected.replace("00:04.500 --> 00:06.000", "00:00:03.500 --> 00:00:05.000")
    assert output == expected
    assert "Dropped 1" in result["summary"]
    assert source.read_bytes() == before


@pytest.mark.parametrize("offset, expected", [
    ("1.25", "Review <00:00:02.750>and <00:00:03.500>submit"),
    ("-1.75", "Review and <00:00:00.500>submit"),
])
def test_shift_moves_inline_reveal_times(tmp_path, offset, expected):
    source = tmp_path / "help.vtt"
    source.write_text("WEBVTT\n\n00:01.000 --> 00:03.000\nReview <00:01.500>and <00:02.250>submit\n")
    result = shift(source, offset)
    output = Path(result["outputs"][0]).read_text()
    assert video.read_cues(output)[0][2] == expected


@pytest.mark.parametrize("markers", [
    "<00:01.000>", "<00:03.000>", "<00:02.500>then <00:02.000>",
])
def test_bad_inline_timing_never_publishes_a_partial_shift(tmp_path, markers):
    source = tmp_path / "review.vtt"
    source.write_text(f"WEBVTT\n\n00:01.000 --> 00:03.000\nCheck {markers}again\n")
    result = shift(source, "1")
    assert result["status"] == "problem"
    assert "Inline timestamps" in result["problem"]
    assert list(tmp_path.iterdir()) == [source]
