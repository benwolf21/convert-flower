import json
import shutil
import sys
from pathlib import Path

import pytest

from convert_flower import petals

needs_ffmpeg = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='needs ffmpeg')
needs_pandoc = pytest.mark.skipif(not (shutil.which('pandoc') or shutil.which('textutil')), reason='needs pandoc or textutil')

CASES = [
    ('images', 'convert_format', 'beach.jpg', {'to': 'png'}),
    ('images', 'resize', 'beach.jpg', {'width': 400}),
    ('images', 'watermark', 'beach.jpg', {'text': 'hello'}),
    ('images', 'optimize_png', 'logo.png', {}),
    ('images', 'sharpness', 'beach.jpg', {}),
    ('archives', 'extract', 'pack.zip', {}),
    ('archives', 'zip', 'notes.md', {}),
    ('archives', 'gzip', 'notes.md', {}),
    ('archives', 'bag', 'notes.md', {}),
    ('data', 'clean_csv', 'customers.csv', {}),
    ('data', 'inspect_table', 'customers.csv', {}),
    ('data', 'csv_to_json', 'customers.csv', {}),
    ('data', 'csv_to_xlsx', 'customers.csv', {}),
    ('data', 'json_to_csv', 'people.json', {}),
    ('data', 'format_json', 'order.json', {}),
    ('data', 'json_to_yaml', 'order.json', {}),
    ('data', 'yaml_to_json', 'config.yaml', {}),
    ('data', 'unique_lines', 'notes.txt', {}),
    ('data', 'count_words', 'notes.txt', {}),
    ('privacy', 'inspect', 'beach.jpg', {}),
    ('privacy', 'clean', 'beach.jpg', {}),
]
MEDIA = [
    ('video', 'trim', 'clip.mp4', {'start': '1', 'end': '3'}),
    ('video', 'compress', 'clip.mp4', {'quality': 'low'}),
    ('video', 'gif', 'clip.mp4', {'start': '0', 'end': '2'}),
    ('video', 'audio', 'clip.mp4', {}),
    ('video', 'rotate', 'clip.mp4', {'degrees': '90'}),
    ('video', 'speed', 'clip.mp4', {'factor': '2'}),
    ('video', 'mute', 'clip.mp4', {}),
    ('audio', 'convert', 'tone.wav', {'to': 'mp3'}),
    ('audio', 'convert', 'tone.wav', {'to': 'flac'}),
    ('audio', 'checked_export', 'tone.wav', {'container': 'aiff', 'bits': '24'}),
    ('privacy', 'inspect', 'clip.mp4', {}),
    ('privacy', 'clean', 'clip.mp4', {}),
]


def check(result, files, name):
    assert result.get('status') != 'problem', result.get('problem')
    for out in result.get('outputs', []) or ([result['output']] if result.get('output') else []):
        assert Path(out).exists(), out
    assert (files / name).exists()


MAC_ONLY = {('images', 'convert_format'): 'macOS only: converts with sips', ('archives', 'bag'): 'macOS only: uses the macOS system library'}


@pytest.mark.parametrize('petal,action,name,options', CASES)
def test_petal(files, petal, action, name, options):
    if sys.platform != 'darwin' and (petal, action) in MAC_ONLY:
        pytest.skip(MAC_ONLY[(petal, action)])
    check(petals.run(petal, action, files / name, options), files, name)


@needs_ffmpeg
@pytest.mark.parametrize('petal,action,name,options', MEDIA)
def test_media_petal(files, petal, action, name, options):
    check(petals.run(petal, action, files / name, options), files, name)


@needs_pandoc
@pytest.mark.parametrize('to', ['docx', 'html'])
def test_documents(files, to):
    check(petals.run('documents', 'convert', files / 'notes.md', {'to': to}), files, 'notes.md')


def test_privacy_finds_and_removes_gps(files):
    seen = json.dumps(petals.run('privacy', 'inspect', files / 'beach.jpg')['metadata'])
    assert 'iPhone 15 Pro' in seen and 'GPS' in seen
    clean = petals.run('privacy', 'clean', files / 'beach.jpg')
    after = json.dumps(petals.run('privacy', 'inspect', Path(clean['output']))['metadata'])
    assert 'iPhone 15 Pro' not in after and 'GPSInfo' not in after


def test_identify_sees_through_a_wrong_extension(files):
    fake = files / 'photo.pdf'
    fake.write_bytes((files / 'logo.png').read_bytes())
    result = petals.identify_file(fake)
    assert result['status'] == 'disagreement'
    assert 'image' in result['content_families']


def test_petals_for_a_photo():
    ids = [p['id'] for p in petals.petals_for('x.jpg')]
    assert {'images', 'privacy', 'archives'} <= set(ids) and 'video' not in ids


def test_archive_refuses_escaping_paths(tmp_path):
    import zipfile
    bad = tmp_path / 'evil.zip'
    with zipfile.ZipFile(bad, 'w') as z:
        z.writestr('../../outside.txt', 'gotcha')
    result = petals.run('archives', 'extract', bad)
    assert result.get('status') == 'problem' or 'error' in json.dumps(result).lower()
    assert not (tmp_path.parent.parent / 'outside.txt').exists()


def test_clean_csv_removes_empty_rows_duplicates_and_shouting_emails(files):
    result = petals.run('data', 'clean_csv', files / 'customers.csv')
    text = Path(result['output']).read_text()
    assert text.splitlines() == ['Name,Phone,Email', 'Jean Dupont,(310) 555-0101,jean@mail.com', 'Ana Ruiz,+1 323 555 0199,ana@mail.com']
    assert result['details']['duplicate_rows_removed'] == 1 and result['details']['empty_rows_removed'] == 1


@pytest.mark.parametrize('action,options', [('subtitle_shift', {'shift': '-0.5'}), ('subtitle_convert', {})])
def test_subtitles(tmp_path, action, options):
    srt = tmp_path / 'film.srt'
    srt.write_text('1\n00:00:01,000 --> 00:00:03,000\nBonjour\n\n2\n00:00:04,000 --> 00:00:06,500\nAu revoir\n')
    result = petals.run('video', action, srt, options)
    assert result.get('status') != 'problem', result.get('problem')
    assert 'Bonjour' in Path(result['outputs'][0]).read_text()
