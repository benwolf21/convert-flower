#!/usr/bin/env python3
"""Video Toolbox: make clearly named copies beside the original using ffmpeg."""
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


def read_cues(text):
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n").strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            found = STAMP.search(line)
            if found:
                g = found.groups()
                body = "\n".join(lines[i + 1:]).strip("\n")
                if body:
                    cues.append((_ms(*g[0:4]), _ms(*g[4:8]), body))
                break
    return cues


def stamp(ms, comma):
    ms = max(0, int(ms))
    h, rest = divmod(ms, 3600000)
    m, rest = divmod(rest, 60000)
    sec, milli = divmod(rest, 1000)
    return "%02d:%02d:%02d%s%03d" % (h, m, sec, "," if comma else ".", milli)


def write_cues(cues, vtt):
    out = ["WEBVTT", ""] if vtt else []
    for i, (a, b, body) in enumerate(cues, 1):
        out += ([] if vtt else [str(i)]) + ["%s --> %s" % (stamp(a, not vtt), stamp(b, not vtt)), body, ""]
    return "\n".join(out)


def subtitles(args):
    source = Path(args["path"]).expanduser().resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in (".srt", ".vtt") or source.stat().st_size > 5_000_000:
        raise ValueError("Choose a .srt or .vtt subtitle file of at most 5 MB.")
    cues = read_cues(source.read_text(encoding="utf-8-sig"))
    if not cues:
        raise ValueError("No subtitle cues were found in this file.")
    action = args.get("action")
    if action == "subtitle_shift":
        raw = args.get("shift", 0)
        if isinstance(raw, bool) or raw is None:
            raise ValueError("Give a shift in seconds, like 2.5 or -1.")
        shift = float(raw) if isinstance(raw, (int, float)) else (-1 if str(raw).strip().startswith("-") else 1) * seconds(str(raw).strip().lstrip("+-"))
        if not math.isfinite(shift):
            raise ValueError("Give a shift in seconds, like 2.5 or -1.")
        if not -36000 <= shift <= 36000 or shift == 0:
            raise ValueError("Give a shift in seconds that is not zero, up to 10 hours either way.")
        moved = [(a + round(shift * 1000), b + round(shift * 1000), t) for a, b, t in cues]
        kept = [(max(0, a), b, t) for a, b, t in moved if b > 0]
        label, vtt, dropped = "shifted", source.suffix.lower() == ".vtt", len(cues) - len(kept)
        note = "Moved %d cues by %+g seconds%s." % (len(kept), shift, ("; %d cues that would end before the start were dropped" % dropped) if dropped else "")
    else:
        to = str(args.get("to", "")).lower().lstrip(".")
        if to not in ("srt", "vtt") or "." + to == source.suffix.lower():
            raise ValueError("Say which format to convert to, srt or vtt, different from the file's own.")
        kept, label, vtt, note = cues, "as_" + to, to == "vtt", "Converted %d cues to %s." % (len(cues), to.upper())
    with tempfile.TemporaryDirectory(prefix=".video-toolbox-", dir=source.parent) as tmp:
        suffix = ".vtt" if vtt else ".srt"
        staged = Path(tmp) / ("output" + suffix)
        staged.write_text(write_cues(kept, vtt), encoding="utf-8")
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
