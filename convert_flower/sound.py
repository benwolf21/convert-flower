"""Audio petal: everyday format changes, plus the checked WAV/AIFF export that proves every sample survived."""
import shutil
import subprocess
from pathlib import Path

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
    codec, suffix = CODECS[to]
    target = source.with_name('%s converted%s' % (source.stem, suffix))
    n = 2
    while target.exists():
        target = source.with_name('%s converted %d%s' % (source.stem, n, suffix)); n += 1
    done = subprocess.run([ffmpeg, '-nostdin', '-loglevel', 'error', '-n', '-i', str(source), '-vn', '-map_metadata', '0'] + codec + [str(target)],
                          capture_output=True, text=True, timeout=1800)
    if done.returncode or not target.exists():
        target.unlink(missing_ok=True)
        raise ValueError('ffmpeg could not convert this file: ' + done.stderr.strip()[:300])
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
