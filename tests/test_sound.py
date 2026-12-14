"""Simulate a competing export without depending on scheduler timing or ffmpeg."""
import subprocess
from pathlib import Path

import pytest

from convert_flower import sound


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(sound.shutil, 'which', lambda name: name)
    path = tmp_path / 'mix.wav'
    path.write_bytes(b'original')
    return path


def test_concurrent_export_keeps_both_files(source, monkeypatch):
    other = source.with_name('mix converted.flac')

    def encode(cmd, **kwargs):
        other.write_bytes(b'other export')
        output = Path(cmd[-1])
        if output.exists():
            return subprocess.CompletedProcess(cmd, 1, stderr='already exists')
        output.write_bytes(b'new export')
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(sound.subprocess, 'run', encode)
    result = sound.run({'action': 'convert', 'path': source, 'to': 'flac'})
    assert other.read_bytes() == b'other export'
    assert Path(result['output']).name == 'mix converted 2.flac'
    assert Path(result['output']).read_bytes() == b'new export'
    assert source.read_bytes() == b'original'


@pytest.mark.parametrize('failure', ['timeout', 'interrupted', 'empty'])
def test_failed_export_leaves_no_output(source, monkeypatch, failure):
    def encode(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b'' if failure == 'empty' else b'partial')
        if failure == 'timeout':
            raise subprocess.TimeoutExpired(cmd, 1800)
        return subprocess.CompletedProcess(cmd, int(failure == 'interrupted'), stderr='')

    monkeypatch.setattr(sound.subprocess, 'run', encode)
    result = sound.run({'action': 'convert', 'path': source, 'to': 'flac'})
    assert result['status'] == 'problem'
    assert list(source.parent.iterdir()) == [source]
    assert source.read_bytes() == b'original'


def make_wave(path, frames=48000):
    import wave
    with wave.open(str(path), 'wb') as writer:
        writer.setparams((2, 2, 48000, 0, 'NONE', ''))
        writer.writeframes(b'\x01\x00\x02\x00' * frames)
    return path.read_bytes()


@pytest.mark.parametrize('action', ['convert', 'checked_export'])
@pytest.mark.parametrize('damage', ['half', 'last_byte', 'empty', 'partial_frame', 'overrun'])
def test_incomplete_wave_never_publishes_a_copy_or_report(tmp_path, action, damage):
    if not sound.shutil.which('ffmpeg') or not sound.shutil.which('ffprobe'):
        pytest.skip('requires ffmpeg and ffprobe')
    path = tmp_path / 'take.wav'
    raw = make_wave(path, 0 if damage == 'empty' else 48000)
    if damage in ('half', 'last_byte'):
        raw = raw[:-96000 if damage == 'half' else -1]
    elif damage == 'partial_frame':
        # Retain the pad byte while declaring a nonintegral stereo frame count.
        raw = raw[:40] + (len(raw) - 45).to_bytes(4, 'little') + raw[44:]
    elif damage == 'overrun':
        raw = raw[:40] + (len(raw) - 40).to_bytes(4, 'little') + raw[44:]
    path.write_bytes(raw)
    result = sound.run({'action': action, 'path': path, 'to': 'wav'})
    assert result['status'] == 'problem'
    assert 'WAV' in result['problem']
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == raw


def test_odd_metadata_before_pcm_is_skipped_without_scanning_for_data_text(tmp_path):
    path = tmp_path / 'renamed.bin'
    raw = make_wave(path, 10)
    metadata = b'JUNK' + (5).to_bytes(4, 'little') + b'data!\x00'
    body = raw[8:36] + metadata + raw[36:]
    path.write_bytes(b'RIFF' + len(body).to_bytes(4, 'little') + body)
    sound.audio.check_wave_layout(path)


@pytest.mark.parametrize('offset', [28, 32])
def test_bad_pcm_alignment_is_detected_without_a_wave_extension(tmp_path, offset):
    path = tmp_path / 'renamed.bin'
    raw = bytearray(make_wave(path, 10))
    raw[offset] ^= 1
    path.write_bytes(raw)
    with pytest.raises(ValueError, match='layout'):
        sound.audio.check_wave_layout(path)


def test_real_checked_export_retains_all_stereo_frames(tmp_path):
    import json
    if not sound.shutil.which('ffmpeg') or not sound.shutil.which('ffprobe'):
        pytest.skip('requires ffmpeg and ffprobe')
    path = tmp_path / 'control.wav'
    raw = make_wave(path, 48000)
    result = sound.run({'action': 'checked_export', 'path': path, 'bits': 24})
    assert result['status'] == 'completed'
    identity = json.loads(Path(result['outputs'][1]).read_text())['sample_identity_check']
    assert identity['status'] == 'verified_equal'
    assert identity['frames'] == 48000
    assert path.read_bytes() == raw


def test_missing_vorbis_offers_only_known_alternatives_without_switching(source, monkeypatch):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if '-encoders' in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=' A....D libopus  Opus\n A....D flac  FLAC\n')
        return subprocess.CompletedProcess(cmd, 1, stderr="Unknown encoder 'libvorbis'\n" + str(source))

    monkeypatch.setattr(sound.subprocess, 'run', run)
    result = sound.run({'action': 'convert', 'path': source, 'to': 'ogg'})
    assert result['status'] == 'problem'
    assert 'libvorbis' in result['problem']
    assert 'OPUS' in result['problem'] and 'FLAC' in result['problem']
    assert 'MP3' not in result['problem']
    assert source.name not in result['problem']
    assert len(calls) == 2 and '-encoders' in calls[1]
    assert list(source.parent.iterdir()) == [source]


@pytest.mark.parametrize('reason', ['timeout', 'decode', 'unavailable'])
def test_failure_does_not_echo_private_paths_or_command_lines(source, monkeypatch, reason):
    def run(cmd, **kwargs):
        if reason == 'timeout' or '-encoders' in cmd:
            raise subprocess.TimeoutExpired(cmd, 10)
        detail = "Unknown encoder 'libvorbis'" if reason == 'unavailable' else 'Invalid data'
        return subprocess.CompletedProcess(cmd, 1, stderr=detail + ' ' + str(source))

    monkeypatch.setattr(sound.subprocess, 'run', run)
    result = sound.run({'action': 'convert', 'path': source, 'to': 'ogg'})
    assert result['status'] == 'problem'
    assert source.name not in result['problem']
    assert str(source.parent) not in result['problem']
    assert list(source.parent.iterdir()) == [source]


@pytest.mark.parametrize('target,encoder,codec', [
    ('opus', 'libopus', 'opus'),
    ('ogg', 'libvorbis', 'vorbis'),
])
def test_codec_and_channels_match_explicit_choice(tmp_path, target, encoder, codec):
    import json
    ffmpeg, ffprobe = (sound.shutil.which(name) for name in ('ffmpeg', 'ffprobe'))
    if not ffmpeg or not ffprobe:
        pytest.skip('requires ffmpeg and ffprobe')
    encoders = subprocess.check_output([ffmpeg, '-hide_banner', '-encoders'], text=True)
    if encoder not in encoders.split():
        pytest.skip('encoder unavailable: ' + encoder)
    source = tmp_path / 'stereo.wav'
    raw = make_wave(source)
    result = sound.run({'action': 'convert', 'path': source, 'to': target})
    assert result['status'] == 'completed'
    output = Path(result['output'])
    assert output.suffix == '.' + target
    assert 'lossy' in result['summary']
    probe = subprocess.check_output([ffprobe, '-v', 'error', '-show_entries',
                                     'stream=codec_name,channels', '-of', 'json', str(output)])
    assert json.loads(probe)['streams'] == [{'codec_name': codec, 'channels': 2}]
    assert source.read_bytes() == raw
