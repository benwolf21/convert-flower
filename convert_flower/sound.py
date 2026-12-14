"""Audio petal: everyday format changes, plus checked WAV/AIFF export."""
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import audio

CODECS = {'mp3': (['-c:a', 'libmp3lame', '-b:a', '320k'], '.mp3'), 'aac': (['-c:a', 'aac', '-b:a', '256k'], '.m4a'),
          'flac': (['-c:a', 'flac'], '.flac'), 'wav': (['-c:a', 'pcm_s24le'], '.wav'), 'aiff': (['-c:a', 'pcm_s24be'], '.aiff'),
          'ogg': (['-c:a', 'libvorbis', '-q:a', '7'], '.ogg'),
          'opus': (['-c:a', 'libopus', '-b:a', '160k'], '.opus')}


def encoder_problem(ffmpeg, target):
    """Suggest explicit choices only when this build lists their audio encoders."""
    encoder = CODECS[target][0][1]
    message = f'This FFmpeg build lacks {encoder} for {target.upper()}. No copy was saved.'
    try:
        listing = subprocess.run([ffmpeg, '-hide_banner', '-encoders'], capture_output=True,
                                 text=True, errors='replace', timeout=10)
    except (OSError, subprocess.SubprocessError):
        return message
    if listing.returncode:
        return message
    available = set()
    for line in listing.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0].startswith('A'):
            available.add(fields[1])
    choices = [name.upper() for name, (options, _) in CODECS.items()
               if name != target and options[1] in available]
    if choices:
        message += ' Other formats listed by FFmpeg include ' + ', '.join(choices) + '.'
    return message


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
        done = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=1800)
        if done.returncode:
            # FFmpeg diagnostics can include recording names and temporary paths.
            error = (done.stderr or '').lower()
            if 'unknown encoder' in error or 'encoder not found' in error:
                raise ValueError(encoder_problem(ffmpeg, to))
            if 'no space left on device' in error:
                raise ValueError('Not enough space for the export. Check free space before retrying.')
            raise ValueError('FFmpeg could not complete the export. Check the source audio and output format.')
        if not encoded.is_file() or not encoded.stat().st_size:
            raise ValueError('FFmpeg produced no audio. Check that the source contains a playable audio stream.')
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
    lossy = to in ('mp3', 'aac', 'ogg', 'opus')
    return {'status': 'completed', 'output': str(target), 'outputs': [str(target)],
            'summary': 'Saved the %s copy. The original is unchanged.' % to.upper()
                       + (' This format uses lossy compression.' if lossy else '')}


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
    except subprocess.TimeoutExpired:
        return {'status': 'problem', 'problem': 'Audio processing timed out. Try a shorter test clip.'}
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        return {'status': 'problem', 'problem': str(error)}
