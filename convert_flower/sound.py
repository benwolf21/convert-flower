"""Audio petal: everyday format changes, plus the checked WAV/AIFF export that proves every sample survived."""
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import audio

CODECS = {'mp3': (['-c:a', 'libmp3lame', '-b:a', '320k'], '.mp3'), 'aac': (['-c:a', 'aac', '-b:a', '256k'], '.m4a'),
          'flac': (['-c:a', 'flac'], '.flac'), 'wav': (['-c:a', 'pcm_s24le'], '.wav'), 'aiff': (['-c:a', 'pcm_s24be'], '.aiff'),
          'ogg': (['-c:a', 'libvorbis', '-q:a', '7'], '.ogg')}


def convert(path, to):
    source = Path(path).expanduser().resolve(strict=True)
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise ValueError('Audio conversion needs ffmpeg (brew install ffmpeg).')
    if to not in CODECS:
        raise ValueError('Choose one of: ' + ', '.join(CODECS) + '.')
    audio.check_wave_layout(source)
    codec, suffix = CODECS[to]
    # Keep partial encodes private. Publishing a hard link on the same volume
    # reserves the name and makes the complete file visible in one operation.
    with TemporaryDirectory(dir=source.parent, prefix='.flower-') as scratch:
        encoded = Path(scratch) / ('audio' + suffix)
        cmd = [ffmpeg, '-nostdin', '-loglevel', 'error', '-xerror', '-abort_on', 'empty_output_stream', '-n', '-i', str(source),
               '-vn', '-map_metadata', '0'] + codec + [str(encoded)]
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if done.returncode or not encoded.is_file() or not encoded.stat().st_size:
            detail = done.stderr.strip()[:300] or 'No complete audio file was produced.'
            raise ValueError('ffmpeg could not convert this file: ' + detail)
        audio.check_wave_layout(encoded)
        n = 1
        while True:
            number = '' if n == 1 else f' {n}'
            target = source.with_name(f'{source.stem} converted{number}{suffix}')
            try:
                os.link(encoded, target)
                break
            except FileExistsError:
                n += 1
    lossy = to in ('mp3', 'aac', 'ogg')
    return {'status': 'completed', 'output': str(target), 'outputs': [str(target)],
            'summary': 'Saved a %s copy%s; the original is unchanged.' % (to.upper(), ' (lossy: some detail is thrown away)' if lossy else '')}


def run(args):
    try:
        action = args.get('action')
        if action == 'convert':
            return convert(args.get('path'), str(args.get('to', '')).lower())
        if action == 'checked_export':
            recipe = '%s|%s|%s|%s' % (args.get('container', 'wav'), args.get('bits', 24), args.get('rate', 0), args.get('dither', 'none'))
            source = Path(args['path']).expanduser().resolve(strict=True)
            target, report = audio.export(source, source.parent, recipe)
            return {'status': 'completed', 'output': str(target), 'outputs': [str(target), str(report)],
                    'summary': 'Saved a checked %s copy and a report of what was measured and proven; the original is unchanged.' % str(args.get('container', 'wav')).upper()}
        raise ValueError('Choose convert or checked_export.')
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        return {'status': 'problem', 'problem': str(error)}
