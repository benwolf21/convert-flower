#!/usr/bin/env python3
"""Video Toolbox: make clearly named copies beside the original using ffmpeg."""
from dataclasses import dataclass
import json
import math
import os
import re
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile

NAME = "video_toolbox"
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def seconds(value):
    """Accept finite nonnegative seconds or colon-separated time."""
    if isinstance(value, bool):
        raise ValueError("Time must be seconds or HH:MM:SS.")
    parts = str(value).split(":")
    if not 1 <= len(parts) <= 3:
        raise ValueError("Time must be seconds or HH:MM:SS.")
    numbers = [float(p) for p in parts]
    if any(not math.isfinite(n) or n < 0 for n in numbers) or any(n >= 60 for n in numbers[1:]):
        raise ValueError("Invalid time.")
    return sum(n * 60 ** i for i, n in enumerate(reversed(numbers)))


def command(argv):
    done = subprocess.run(argv, capture_output=True, text=True, timeout=1800)
    if done.returncode:
        raise ValueError(done.stderr[-1600:] or "ffmpeg could not process this video.")
    return done.stdout


def probe(path):
    return json.loads(command([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-show_data_hash", "sha256", "-of", "json", str(path)]))


def signature(info):
    keys = ("codec_type", "codec_name", "codec_tag_string", "width", "height", "pix_fmt", "profile", "level", "r_frame_rate", "time_base", "sample_rate", "channels", "channel_layout", "extradata_hash")
    return [{k: s.get(k) for k in keys} for s in info["streams"]]


def publish(staged, source, label, suffix):
    # Hard links atomically refuse collisions, including symlinks and concurrent jobs.
    for i in range(1, 10001):
        target = source.with_name(f"{source.stem}_{label}{'' if i == 1 else '_' + str(i)}{suffix}")
        try:
            os.link(staged, target)
            return str(target)
        except FileExistsError:
            continue
    raise ValueError("Too many existing output names.")


STAMP = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


def _ms(h, m, sec, frac):
    return ((int(h or 0) * 60 + int(m)) * 60 + int(sec)) * 1000 + int(frac.ljust(3, "0"))


@dataclass(frozen=True)
class Caption:
    start: int
    end: int
    body: str
    identifier: str
    settings: str


def caption_blocks(text):
    """Yield timed captions and keep untimed WebVTT blocks in source order."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    for n, block in enumerate(re.split(r"\n\s*\n", normalized), 1):
        lines = block.split("\n")
        if re.match(r"^(NOTE|STYLE|REGION)(?:\s|$)", lines[0]) and "-->" not in lines[0]:
            yield block
            continue
        if n == 1 and lines[0].startswith("WEBVTT") and "-->" not in block:
            yield block
            continue
        if not block:
            continue
        i = 0 if "-->" in lines[0] else 1  # optional cue identifier
        error = f"Check caption block {n}. Each cue needs valid start and end times and text."
        found = STAMP.match(lines[i].strip()) if i < len(lines) else None
        if not found or (found.string[found.end():] and not found.string[found.end()].isspace()):
            raise ValueError(error)
        g = found.groups()
        start, end = _ms(*g[0:4]), _ms(*g[4:8])
        body = "\n".join(lines[i + 1:])
        if (any(int(g[k]) >= 60 for k in (1, 2, 5, 6)) or end <= start
                or not body.strip() or any(STAMP.match(line.strip()) for line in lines[i + 1:])):
            raise ValueError(error)
        yield Caption(start, end, body, lines[0] if i else "", found.string[found.end():])


def cue_values(blocks):
    return [(c.start, c.end, c.body) for c in blocks if isinstance(c, Caption)]


def read_cues(text):
    return cue_values(caption_blocks(text))


def stamp(ms, comma):
    ms = max(0, int(ms))
    h, rest = divmod(ms, 3600000)
    m, rest = divmod(rest, 60000)
    sec, milli = divmod(rest, 1000)
    return "%02d:%02d:%02d%s%03d" % (h, m, sec, "," if comma else ".", milli)


INLINE_TIME = re.compile(r"<(?:(\d{2,}):)?([0-5]\d):([0-5]\d)\.(\d{3})>")


def shift_vtt(blocks, delta):
    output = []
    for block in blocks:
        if isinstance(block, str):
            output.append(block)
            continue
        if block.end + delta <= 0:
            continue
        start = max(0, block.start + delta)
        timing = f"{stamp(start, False)} --> {stamp(block.end + delta, False)}{block.settings}"
        previous = block.start

        def move_marker(match):
            nonlocal previous
            time = _ms(*match.groups())
            if not previous < time < block.end:
                raise ValueError("Inline timestamps must increase inside their caption.")
            previous = time
            # Already visible at the clipped start. Keep the words, omit the marker.
            return "<" + stamp(time + delta, False) + ">" if time + delta > start else ""

        body = INLINE_TIME.sub(move_marker, block.body)
        prefix = block.identifier + "\n" if block.identifier else ""
        output.append(prefix + timing + "\n" + body)
    if not isinstance(blocks[0], str) or not blocks[0].startswith("WEBVTT"):
        output.insert(0, "WEBVTT")
    return "\n\n".join(output) + "\n"


def write_cues(cues, vtt):
    out = ["WEBVTT", ""] if vtt else []
    for i, (a, b, body) in enumerate(cues, 1):
        out += ([] if vtt else [str(i)]) + ["%s --> %s" % (stamp(a, not vtt), stamp(b, not vtt)), body, ""]
    return "\n".join(out)


def subtitles(args):
    source = Path(args["path"]).expanduser().resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in (".srt", ".vtt") or source.stat().st_size > 5_000_000:
        raise ValueError("Choose a .srt or .vtt subtitle file of at most 5 MB.")
    blocks = list(caption_blocks(source.read_text(encoding="utf-8-sig")))
    cues = cue_values(blocks)
    if not cues:
        raise ValueError("No subtitle cues were found in this file.")
    action = args.get("action")
    if action == "subtitle_shift":
        raw = args.get("shift", 0)
        if isinstance(raw, bool) or raw is None:
            raise ValueError("Give a shift in seconds, like 2.5 or -1.")
        value = str(raw).strip()
        if value.startswith(("--", "++", "+-", "-+")):
            raise ValueError("Use a single sign for the shift.")
        shift = (-1 if value.startswith("-") else 1) * seconds(value.lstrip("+-"))
        if not -36000 <= shift <= 36000 or round(shift * 1000) == 0:
            raise ValueError("Choose a shift of at least one millisecond and at most ten hours.")
        delta = round(shift * 1000)
        kept = [(max(0, a + delta), b + delta, t) for a, b, t in cues if b + delta > 0]
        if not kept:
            raise ValueError("This shift removes every caption. Choose a smaller shift.")
        label, vtt, dropped = "shifted", source.suffix.lower() == ".vtt", len(cues) - len(kept)
        note = f"Shifted {len(kept)} caption(s) by {delta / 1000:+g} seconds."
        if dropped:
            note += f" Dropped {dropped} ending at or before zero."
    else:
        to = str(args.get("to", "")).lower().lstrip(".")
        if to not in ("srt", "vtt") or "." + to == source.suffix.lower():
            raise ValueError("Say which format to convert to, srt or vtt, different from the file's own.")
        kept, label, vtt, note = cues, "as_" + to, to == "vtt", "Converted %d cues to %s." % (len(cues), to.upper())
    with tempfile.TemporaryDirectory(prefix=".video-toolbox-", dir=source.parent) as tmp:
        suffix = ".vtt" if vtt else ".srt"
        staged = Path(tmp) / ("output" + suffix)
        text = shift_vtt(blocks, delta) if action == "subtitle_shift" and vtt else write_cues(kept, vtt)
        staged.write_text(text, encoding="utf-8")
        output = publish(staged, source, label, suffix)
    return {"status": "completed", "outputs": [output], "summary": note + " New file saved; the original is unchanged."}


def run(args):
    try:
        if args.get("action") in ("subtitle_shift", "subtitle_convert"):
            return subtitles(args)
        source = Path(args["path"]).expanduser().resolve(strict=True)
        if not source.is_file():
            raise ValueError("Choose a video file.")
        action = args.get("action")
        info = probe(source)
        duration = float(info["format"]["duration"])
        if not any(s.get("codec_type") == "video" for s in info["streams"]):
            raise ValueError("Choose a file with a video stream.")
        base = [FFMPEG, "-v", "error", "-nostdin", "-n"]
        jobs = []
        suffix = ".mp4"
        inputs = ["-i", str(source)]
        options = []
        with tempfile.TemporaryDirectory(prefix=".video-toolbox-", dir=source.parent) as tmp:
            if action in ("trim", "gif"):
                start, end = seconds(args.get("start", 0)), seconds(args["end"])
                if not start < end <= duration:
                    raise ValueError("Require 0 <= start < end <= video duration.")
                options = ["-ss", str(start), "-t", str(end - start)]
                if action == "gif":
                    if end - start > 30:
                        raise ValueError("GIFs must be at most 30 seconds.")
                    suffix = ".gif"
                    options += ["-filter_complex", "[0:v:0]fps=12,scale=480:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse", "-an", "-loop", "0"]
                else:
                    options += ["-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-crf", "18", "-c:a", "aac"]
            elif action == "compress":
                quality = args.get("quality")
                if quality not in ("high", "medium", "low"):
                    raise ValueError("Choose high, medium or low quality.")
                options = ["-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-crf", str({"high": 18, "medium": 23, "low": 30}[quality]), "-preset", "medium", "-c:a", "aac", "-b:a", "192k"]
            elif action == "audio":
                if not any(s.get("codec_type") == "audio" for s in info["streams"]):
                    raise ValueError("This video has no audio.")
                suffix = ".mp3"
                options = ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-b:a", "320k"]
            elif action == "speed":
                factor = float(args["factor"])
                if not math.isfinite(factor) or not 0.25 <= factor <= 4:
                    raise ValueError("Speed factor is 0.25 to 4.")
                has_audio = any(s.get("codec_type") == "audio" for s in info["streams"])
                atempo = []
                left = factor
                while left > 2 + 1e-9 or left < 0.5 - 1e-9:
                    step = 2.0 if left > 1 else 0.5
                    atempo.append(step)
                    left /= step
                atempo.append(left)
                graph = "[0:v:0]setpts=PTS/%.6f[v]" % factor
                options = ["-filter_complex", graph + (";[0:a:0]" + ",".join("atempo=%.6f" % x for x in atempo) + "[a]" if has_audio else ""), "-map", "[v]"] + (["-map", "[a]", "-c:a", "aac"] if has_audio else []) + ["-c:v", "libx264", "-crf", "18"]
            elif action == "rotate":
                degrees = int(args["degrees"])
                if degrees not in (90, 180, 270):
                    raise ValueError("Rotate by 90, 180 or 270 degrees.")
                turn = {90: "transpose=1", 180: "transpose=1,transpose=1", 270: "transpose=2"}[degrees]
                options = ["-vf", turn, "-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-crf", "18", "-c:a", "copy", "-metadata:s:v:0", "rotate=0"]
            elif action == "mute":
                options = ["-map", "0:v:0", "-an", "-c:v", "copy"]
            elif action == "join":
                paths = [Path(p).expanduser().resolve(strict=True) for p in args["paths"]]
                if len(paths) < 2 or paths[0] != source:
                    raise ValueError("List at least two clips, starting with path.")
                if any(signature(probe(p)) != signature(info) for p in paths[1:]):
                    raise ValueError("Clips are incompatible; codecs, dimensions, frame rates and audio must match.")
                # Fixed local aliases keep concat syntax independent of user filenames.
                for i, p in enumerate(paths):
                    os.symlink(p, Path(tmp) / f"clip{i}")
                listing = Path(tmp) / "clips.txt"
                listing.write_text("".join(f"file 'clip{i}'\n" for i in range(len(paths))))
                inputs = ["-f", "concat", "-safe", "0", "-i", str(listing)]
                suffix = source.suffix
                options = ["-map", "0", "-c", "copy"]
            elif action == "frames":
                times = [seconds(t) for t in args["times"]]
                if not times or len(times) > 100 or any(t >= duration for t in times):
                    raise ValueError("Choose 1–100 frame times within the video.")
                for i, t in enumerate(times):
                    staged = Path(tmp) / f"frame{i}.png"
                    command(base + inputs + ["-ss", str(t), "-map", "0:v:0", "-frames:v", "1", str(staged)])
                    if not staged.is_file():
                        raise ValueError(f"No frame available at {t} seconds.")
                    jobs.append((staged, f"frame_{t:g}s", ".png"))
            else:
                raise ValueError("Choose trim, join, compress, frames, gif, audio, speed, rotate or mute.")
            if action != "frames":
                staged = Path(tmp) / ("output" + suffix)
                command(base + inputs + options + [str(staged)])
                if not staged.is_file() or staged.stat().st_size == 0:
                    raise ValueError("No output was produced.")
                probe(staged)
                jobs.append((staged, action, suffix))
            outputs = [publish(p, source, label, ext) for p, label, ext in jobs]
        return {"status": "completed", "outputs": outputs, "output": outputs[0], "summary": f"Created {len(outputs)} new file(s) beside {source.name}."}
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "problem", "problem": str(exc)}
