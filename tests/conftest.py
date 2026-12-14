import shutil
import subprocess
import zipfile

import pytest
from PIL import Image


@pytest.fixture
def files(tmp_path):
    im = Image.new('RGB', (1600, 1000), (200, 120, 90))
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = 'Apple', 'iPhone 15 Pro'
    exif[0x8825] = {1: 'N', 2: (34.0, 3.0, 12.5), 3: 'W', 4: (118.0, 14.0, 30.1)}
    im.save(tmp_path / 'beach.jpg', exif=exif)
    im.save(tmp_path / 'logo.png')
    (tmp_path / 'customers.csv').write_text('Name,Phone,Email\n  Jean Dupont ,(310) 555-0101,JEAN@MAIL.COM\nJean Dupont,310-555-0101,jean@mail.com\n,,\nAna Ruiz,+1 323 555 0199,ana@mail.com\n')
    (tmp_path / 'order.json').write_text('{"order": 12, "items": [{"name": "croissant", "qty": 6}, {"name": "tart", "qty": 1}]}')
    (tmp_path / 'people.json').write_text('[{"name": "Jean", "city": "Paris"}, {"name": "Ana", "city": "Los Angeles"}]')
    (tmp_path / 'config.yaml').write_text('shop: Petit Pain\nopen: [mon, tue, wed]\n')
    (tmp_path / 'notes.md').write_text('# Opening checklist\n\n- Turn on ovens\n- **Count** the till\n')
    (tmp_path / 'notes.txt').write_text('b\na\nb\nc\n')
    with zipfile.ZipFile(tmp_path / 'pack.zip', 'w') as z:
        z.write(tmp_path / 'notes.md', 'notes.md')
    if shutil.which('ffmpeg'):
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc=size=640x360:rate=30', '-f', 'lavfi', '-i', 'sine=frequency=440',
                        '-t', '6', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-metadata', 'title=Secret title', str(tmp_path / 'clip.mp4')], check=True)
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=220:sample_rate=48000', '-t', '3', '-c:a', 'pcm_s24le', str(tmp_path / 'tone.wav')], check=True)
    return tmp_path
