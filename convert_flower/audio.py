"""Convert Flower writes PCM copies and verifies the resulting file independently."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import threading


def check_wave_layout(path):
    """Validate declared RIFF bounds before a decoder can discard a damaged tail."""
    with Path(path).open('rb') as stream:
        header = stream.read(12)
        if header[:4] != b'RIFF' or header[8:] != b'WAVE':
            return
        end = int.from_bytes(header[4:8], 'little') + 8
        if end > os.fstat(stream.fileno()).st_size:
            raise ValueError('The WAV is shorter than its header declares. Get a complete copy before exporting.')
        frame_bytes = None
        while stream.tell() + 8 <= end:
            chunk = stream.read(8)
            if len(chunk) != 8:
                raise ValueError('The WAV chunk header is incomplete.')
            kind, size = struct.unpack('<4sI', chunk)
            start = stream.tell()
            if start + size > end:
                raise ValueError('A WAV chunk extends past the declared end of the file.')
            if kind == b'fmt ':
                fmt = stream.read(min(40, size))
                if len(fmt) < 16:
                    raise ValueError('The WAV format header is incomplete.')
                codec, channels, rate, byte_rate, align, bits = struct.unpack_from('<HHIIHH', fmt)
                if codec == 0xfffe and len(fmt) >= 40:
                    codec = int.from_bytes(fmt[24:28], 'little')
                if codec in (1, 3):
                    frame_bytes = channels * ((bits + 7) // 8)
                    if not frame_bytes or align != frame_bytes or not rate or byte_rate != rate * align:
                        raise ValueError('The WAV sample layout is inconsistent. Check the original export.')
                else:
                    frame_bytes = None
            elif kind == b'data':
                if not size or (frame_bytes and size % frame_bytes):
                    raise ValueError('The WAV has no samples or ends in a partial audio frame.')
                return
            # RIFF padding follows odd-sized chunks and is outside their payload.
            stream.seek(start + size + size % 2)
        raise ValueError('The WAV has no readable audio data chunk.')


def file_fingerprint(path):
    digest, count = hashlib.sha256(), 0
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
            count += len(chunk)
    return {'sha256': digest.hexdigest(), 'bytes': count}


def preservation(original, measured, requested, identity):
    properties = {}
    for field in ('codec', 'bits', 'sample_rate', 'channels', 'duration'):
        before, after = original[field], measured[field]
        state = 'unchanged' if before == after else 'changed_as_requested'
        if field == 'duration':
            state = 'unchanged' if before == after else 'within_tolerance'
        properties[field] = {'source': before, 'output': after, 'result': state,
                             'evidence': 'Independent ffprobe readback of the encoded file'}
    properties['duration']['tolerance_seconds'] = .05
    properties['sample_identity'] = dict(identity)
    changes = []
    if original['sample_rate'] != measured['sample_rate']:
        changes.append('Resampling changes the audio sample sequence; sample identity is not claimed.')
    if original['bits'] > measured['bits']:
        changes.append('Reducing bit depth can discard precision; discarded detail is not recoverable.')
    if not str(original['codec'] or '').startswith(('pcm_s', 'pcm_u')):
        changes.append('Converting non-integer audio to integer PCM can change samples; exact identity is not claimed.')
    if requested['dither'] != 'none':
        changes.append('Dither is part of the encoding recipe and can add noise; its presence is not independently inferred from the file.')
    unchecked = ['all_metadata_preserved', 'perceptual_quality', 'project_dependencies']
    if identity.get('status') != 'verified_equal':
        unchecked.insert(0, 'sample_identity')
    return {'version': 1, 'scope': 'First audio stream exported as WAV/AIFF integer PCM only',
            'properties': properties, 'expected_changes': changes,
            'not_verified': unchecked,
            'binding_scope': 'Local byte fingerprints identify this measured copy, including after a rename. They are not signatures or proof of universal fidelity.'}


def readback_report(report, output):
    report = Path(report)
    if report.stat().st_size > 1024 * 1024:
        raise ValueError('the export report exceeds its readback limit')
    document = json.loads(report.read_text())
    contract = document.get('preservation') if isinstance(document, dict) else None
    expected = document.get('output_file') if isinstance(document, dict) else None
    if not isinstance(contract, dict) or contract.get('version') != 1 or not isinstance(expected, dict):
        raise ValueError('this export report has no supported output-byte binding')
    measured = file_fingerprint(output)
    if measured != expected:
        raise ValueError('the selected copy no longer matches the measured export report')
    return {'status': 'matches_reported_output_bytes', 'output_file': measured,
            'preservation': contract,
            'scope': 'Matches the local saved report; report authenticity and unmeasured properties are not verified.'}


def decoded_samples(path, ffmpeg, timeout=900):
    """Hash the first audio stream as canonical signed PCM, without buffering it all."""
    process = subprocess.Popen([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', str(path),
                                '-map', '0:a:0', '-vn', '-c:a', 'pcm_s32le',
                                '-f', 's32le', '-'], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
    timer = threading.Timer(timeout, process.kill)
    timer.daemon = True
    timer.start()
    digest, count = hashlib.sha256(), 0
    try:
        while True:
            chunk = process.stdout.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            count += len(chunk)
        if process.wait() or not count:
            raise ValueError('the decoded audio samples could not be compared')
        return digest.hexdigest(), count
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()


def probe(path, ffprobe):
    result = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'a:0', '-show_streams',
                             '-show_format', '-of', 'json', str(path)], capture_output=True, timeout=120)
    if result.returncode:
        raise ValueError('that audio file could not be inspected')
    found = json.loads(result.stdout)
    streams = found.get('streams') or []
    if not streams:
        raise ValueError('that file has no audio stream')
    audio = streams[0]
    return {'codec': audio.get('codec_name'), 'sample_rate': int(audio.get('sample_rate') or 0),
            'channels': int(audio.get('channels') or 0),
            'bits': int(audio.get('bits_per_raw_sample') or audio.get('bits_per_sample') or 0),
            'duration': float(audio.get('duration') or found.get('format', {}).get('duration') or 0)}


def export(source, out_dir, recipe, ffmpeg=None, ffprobe=None):
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    ffprobe = ffprobe or shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        raise ValueError('ffmpeg and ffprobe are needed for checked PCM export')
    try:
        container, bits_text, rate_text, dither = recipe.split('|')
        bits, rate = int(bits_text), int(rate_text)
    except (ValueError, AttributeError) as problem:
        raise ValueError('choose WAV or AIFF, 16 or 24 bits, a sample rate and none or triangular dither') from problem
    if container not in ('wav', 'aiff') or bits not in (16, 24) or dither not in ('none', 'triangular'):
        raise ValueError('PCM export supports WAV/AIFF, 16/24 bits and none/triangular dither')
    if rate and not 8000 <= rate <= 192000:
        raise ValueError('choose a sample rate from 8000 to 192000 Hz, or 0 to keep the original')
    source, out_dir = Path(source), Path(out_dir)
    check_wave_layout(source)
    original_file = file_fingerprint(source)
    original = probe(source, ffprobe)
    rate = rate or original['sample_rate']
    if not original['channels'] or original['duration'] <= 0 or not rate:
        raise ValueError('the source has no measurable audio duration or sample rate')
    out_dir.mkdir(parents=True, exist_ok=True)
    codec = 'pcm_s%d%s' % (bits, 'le' if container == 'wav' else 'be')
    resample = 'aresample=%d:osf=%s:output_sample_bits=%d:dither_method=%s' % (
        rate, 's16' if bits == 16 else 's32', bits, dither)
    with tempfile.TemporaryDirectory(dir=out_dir) as scratch:
        made = Path(scratch) / ('checked.' + container)
        result = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', str(source), '-map', '0:a:0', '-vn',
                                 '-map_metadata', '0', '-af', resample, '-c:a', codec, str(made)],
                                capture_output=True, timeout=900)
        if result.returncode:
            raise ValueError('the PCM copy could not be encoded')
        check_wave_layout(made)
        measured = probe(made, ffprobe)
        if measured['codec'] != codec or measured['bits'] != bits or measured['sample_rate'] != rate:
            raise ValueError('the encoded copy did not match the requested format, bit depth or sample rate')
        if measured['channels'] != original['channels'] or abs(measured['duration'] - original['duration']) > .05:
            raise ValueError('the encoded copy changed the channel count or duration unexpectedly')
        identity = {'status': 'not_checked',
                    'reason': 'Sample identity is not promised when changing sample rate, reducing precision, adding dither, or converting non-integer audio.'}
        verified_properties = ['codec', 'bit_depth', 'sample_rate', 'channels', 'duration']
        not_verified = ['sample_identity', 'all_metadata_preserved', 'perceptual_quality', 'project_dependencies']
        integer_source = str(original['codec'] or '').startswith(('pcm_s', 'pcm_u'))
        if integer_source and 0 < original['bits'] <= bits and rate == original['sample_rate'] and dither == 'none':
            before_samples = decoded_samples(source, ffmpeg)
            after_samples = decoded_samples(made, ffmpeg)
            if before_samples != after_samples:
                raise ValueError('the encoded copy changed audio samples that should have been preserved')
            identity = {'status': 'verified_equal', 'comparison': 'SHA256 of decoded signed 32-bit little-endian PCM',
                        'sha256': before_samples[0], 'decoded_bytes': before_samples[1],
                        'frames': before_samples[1] // (4 * original['channels'])}
            verified_properties.append('sample_identity')
            not_verified.remove('sample_identity')
        if file_fingerprint(source) != original_file:
            raise ValueError('the source changed during export; no checked copy was published')
        requested = {'bits': bits, 'sample_rate': rate, 'container': container, 'dither': dither}
        contract = preservation(original, measured, requested, identity)
        measured_file = file_fingerprint(made)
        stem = '%s %dbit %dHz %s' % (source.stem, bits, rate, dither)
        target = out_dir / (stem + '.' + container)
        index = 2
        while True:
            if target.resolve() == source.resolve():
                raise ValueError('choose a new output file; the original stays untouched')
            try:
                os.link(made, target)
                break
            except FileExistsError:
                target = out_dir / (stem + ' ' + str(index) + '.' + container)
                index += 1
        try:
            checked_report = Path(scratch) / 'check.export.json'
            checked_report.write_text(json.dumps({'source': source.name, 'output': target.name,
                                      'source_file': original_file, 'output_file': measured_file,
                                      'source_audio': original, 'output_audio': measured,
                                      'requested': requested, 'preservation': contract,
                                      'verified': True, 'verified_properties': verified_properties,
                                      'sample_identity_check': identity, 'not_verified': not_verified,
                                      'duration_tolerance_seconds': .05,
                                      'dither_evidence': 'Recorded encoding recipe; dither type cannot be inferred reliably from an arbitrary finished file.'}, indent=2))
            report = target.with_name(target.name + '.export.json')
            index = 2
            while True:
                try:
                    os.link(checked_report, report)
                    break
                except FileExistsError:
                    report = target.with_name(target.name + ' ' + str(index) + '.export.json')
                    index += 1
        except Exception:
            target.unlink()
            raise
    return target, report
