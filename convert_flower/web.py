"""The flower: a small local web page. Only this computer can reach it."""
import json
import re
import shutil
import tempfile
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from . import petals

STATIC = Path(__file__).with_name('static')
WORK = Path(tempfile.gettempdir()) / 'convert-flower'
MAX_UPLOAD = 512 * 1024 * 1024
TEXT_ENDINGS = {'.csv', '.tsv', '.json', '.yaml', '.yml', '.toml', '.xml', '.txt', '.md', '.html'}
REAL_ENDING = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/gif': '.gif', 'image/webp': '.webp', 'image/heic': '.heic',
               'image/tiff': '.tiff', 'application/pdf': '.pdf', 'application/zip': '.zip', 'audio/x-wav': '.wav',
               'audio/mpeg': '.mp3', 'audio/flac': '.flac', 'video/mp4': '.mp4', 'video/quicktime': '.mov'}


def safe_name(name):
    name = re.sub(r'[^\w .()\-]+', '_', Path(unquote(name or 'file')).name).strip(' .')
    if len(name.encode('utf-8')) > 120:
        suffix = Path(name).suffix
        if len(suffix.encode('utf-8')) > 24:
            suffix = ''
        prefix = name.encode('utf-8')[:120 - len(suffix.encode('utf-8'))]
        name = prefix.decode('utf-8', errors='ignore') + suffix
    return name or 'file'


class Flower(BaseHTTPRequestHandler):
    server_version = 'ConvertFlower'
    active_folders = set()
    active_lock = threading.Lock()

    def log_message(self, *args):
        pass

    def reply(self, code, body, kind='application/json'):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def folder(self, token):
        if not re.fullmatch(r'[0-9a-f]{32}', token or ''):
            raise ValueError('unknown file')
        path = WORK / token
        if not path.is_dir():
            raise ValueError('unknown file')
        return path

    def do_GET(self):
        if self.path in ('/', '/index.html'):
            return self.reply(200, (STATIC / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        m = re.fullmatch(r'/static/(flower(?:-[a-z]+)?\.webp)', self.path)
        if m and (STATIC / m.group(1)).is_file():
            return self.reply(200, (STATIC / m.group(1)).read_bytes(), 'image/webp')
        if self.path == '/api/petals':
            return self.reply(200, petals.describe())
        m = re.fullmatch(r'/api/file/([0-9a-f]{32})/(.+)', self.path)
        if m:
            try:
                # Published names include converter suffixes beyond the upload limit.
                name = unquote(m.group(2))
                if Path(name).name != name:
                    raise ValueError
                file = (self.folder(m.group(1)) / name).resolve()
                if file.parent != (WORK / m.group(1)).resolve() or not file.is_file():
                    raise ValueError
            except ValueError:
                return self.reply(404, {'problem': 'not found'})
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            fallback = re.sub(r'[^a-zA-Z0-9_. -]', '_', file.name)
            self.send_header('Content-Disposition',
                             f'''attachment; filename="{fallback}"; filename*=UTF-8''{quote(file.name)}''')
            self.send_header('Content-Length', str(file.stat().st_size))
            self.end_headers()
            with file.open('rb') as f:
                shutil.copyfileobj(f, self.wfile)
            return
        self.reply(404, {'problem': 'not found'})

    def do_POST(self):
        size = int(self.headers.get('Content-Length') or 0)
        if self.path == '/api/upload':
            if not 0 < size <= MAX_UPLOAD:
                return self.reply(413, {'problem': 'Files up to 512 MB.'})
            token = uuid.uuid4().hex
            folder = WORK / token
            folder.mkdir(parents=True)
            target = folder / safe_name(self.headers.get('X-Filename'))
            with target.open('wb') as f:
                left = size
                while left:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left:
                target.unlink()
                folder.rmdir()
                return self.reply(400, {'problem': 'The upload stopped early. Choose the complete file again.'})
            found = petals.identify_file(target)
            note = None
            real = REAL_ENDING.get((found.get('system_file') or {}).get('mime'))
            if found.get('disagreements') and real and target.suffix.lower() != real:
                fixed = folder / safe_name(target.with_suffix(real).name)
                target.rename(fixed)
                note = 'Saved it as %s so the right petals open.' % fixed.name
                target = fixed
            return self.reply(200, {'token': token, 'name': target.name, 'bytes': target.stat().st_size, 'renamed': note,
                                    'identify': {k: found.get(k) for k in ('status', 'summary', 'content_families', 'disagreements', 'extension')},
                                    'petals': petals.petals_for(target.name)})
        if self.path == '/api/run':
            active = None
            try:
                body = json.loads(self.rfile.read(min(size, 65536)) or b'{}')
                folder = self.folder(body.get('token'))
                source = folder / safe_name(body.get('name'))
                # Each download list is a directory diff. Keep one writer per upload.
                with self.active_lock:
                    if folder not in self.active_folders:
                        self.active_folders.add(folder)
                        active = folder
                if active is None:
                    return self.reply(409, {'status': 'problem', 'problem': 'This file is still processing. Try again when it finishes.'})
                before = {p.name for p in folder.iterdir()}
                result = petals.run(body.get('petal', ''), body.get('action', ''), source, body.get('options') or {})
                made = sorted(p.name for p in folder.iterdir() if p.name not in before and p.is_file())
                for p in folder.iterdir():
                    if p.is_dir() and p.name not in before:
                        archive = shutil.make_archive(str(p), 'zip', p)
                        made.append(Path(archive).name)
                preview = next((folder / n for n in made if (folder / n).suffix.lower() in TEXT_ENDINGS and (folder / n).stat().st_size < 200_000), None)
                if preview:
                    result['preview'] = '\n'.join(preview.read_text(errors='replace').splitlines()[:12])
                result['files'] = [{'name': n, 'url': '/api/file/%s/%s' % (body['token'], quote(n))} for n in made]
                return self.reply(200, result)
            except (ValueError, KeyError, OSError) as error:
                return self.reply(400, {'status': 'problem', 'problem': str(error)})
            finally:
                if active is not None:
                    with self.active_lock:
                        self.active_folders.discard(active)
        self.reply(404, {'problem': 'not found'})


def serve(port=8765, open_browser=True):
    WORK.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(('127.0.0.1', port), Flower)
    url = 'http://127.0.0.1:%d/' % port
    print('Convert Flower is open at %s  (Ctrl+C to close)' % url)
    if open_browser:
        threading.Timer(0.6, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
