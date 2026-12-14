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
