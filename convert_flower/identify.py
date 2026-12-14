"""Read-only content evidence for Convert Flower's existing file inspector.

Identification is separate from decoding, integrity and conversion. No updater,
archive expansion, installation, conversion or file renaming is performed here.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time

FILE = '/usr/bin/file'
MAX_SOURCE = 512 * 1024 ** 2
MAX_OUTPUT = 1024 ** 2
INSTALL = Path.home() / '.convert-flower/siegfried.json'

EXTENSIONS = {
    'audio': {'wav', 'mp3', 'aiff', 'aif', 'flac', 'm4a', 'aac', 'ogg', 'opus', 'wma', 'caf'},
    'image': {'png', 'jpg', 'jpeg', 'heic', 'heif', 'webp', 'tiff', 'tif', 'bmp', 'gif', 'avif', 'psd'},
    'video': {'mp4', 'mov', 'm4v', 'mkv', 'avi', 'webm', 'mpg', 'mpeg'},
    'document': {'pdf', 'rtf', 'doc', 'docx', 'odt', 'html', 'htm', 'epub', 'pptx', 'xlsx'},
    'archive': {'zip', 'rar', '7z', 'tar', 'gz', 'gzip', 'tgz', 'bz2', 'tbz2', 'xz', 'txz', 'zst', 'zstd', 'tzst'},
    'text/data': {'txt', 'md', 'markdown', 'json', 'yaml', 'yml', 'csv', 'tsv', 'toml', 'xml'},
    'music notation': {'mid', 'midi', 'abc', 'musicxml', 'mxl'},
}
CONTAINER_DOCUMENTS = {'docx', 'xlsx', 'pptx', 'odt', 'epub'}
MIME = re.compile(r'[a-zA-Z0-9!#$&^_.+-]+/[a-zA-Z0-9!#$&^_.+-]+\Z')


def revision(path):
    info = Path(path).lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Choose a regular local file; symbolic links and special files are not followed.')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def command(arguments, timeout=15):
    """Bound the owned process, CPU use and captured output without pipes filling."""
    def limits():
        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT, MAX_OUTPUT))
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                   start_new_session=True, preexec_fn=limits)
        try:
            process.wait(timeout=timeout)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise
        if max(out.tell(), err.tell()) >= MAX_OUTPUT:
            raise ValueError('The identifier exceeded its output limit; no partial identification was accepted.')
        out.seek(0)
        err.seek(0)
        return {'code': process.returncode, 'out': out.read(MAX_OUTPUT).decode('utf-8', 'replace'),
                'err': err.read(MAX_OUTPUT).decode('utf-8', 'replace')}


def family(mime):
    if not isinstance(mime, str):
        return None
    if mime in ('audio/midi', 'audio/x-midi', 'application/vnd.recordare.musicxml', 'application/vnd.recordare.musicxml+xml'):
        return 'music notation'
    for prefix in ('image', 'audio', 'video'):
        if mime.startswith(prefix + '/'):
            return prefix
    if mime in {'application/zip', 'application/x-tar', 'application/gzip', 'application/x-gzip',
                'application/x-bzip2', 'application/x-xz', 'application/zstd', 'application/x-7z-compressed',
                'application/vnd.rar', 'application/x-rar'}:
        return 'archive'
    if mime in {'application/pdf', 'application/rtf', 'text/rtf', 'text/html', 'application/msword',
                'application/epub+zip', 'application/vnd.ms-excel', 'application/vnd.ms-powerpoint'} or \
            mime.startswith(('application/vnd.openxmlformats-officedocument.', 'application/vnd.oasis.opendocument.')):
        return 'document'
    if mime.startswith('text/') or mime in {'application/json', 'application/xml', 'application/toml', 'application/yaml', 'application/x-yaml'}:
        return 'text/data'
    return None


def system_evidence(path, runner):
    try:
        mime = runner([FILE, '-b', '--mime-type', '--', str(path)])
        description = runner([FILE, '-b', '--', str(path)])
        value = mime['out'].strip()
        if mime['code'] or description['code'] or not MIME.fullmatch(value):
            raise ValueError('The system identifier returned incomplete evidence.')
        return {'status': 'identified', 'mime': value, 'family': family(value),
                'description': description['out'].strip()[:4096], 'source': '/usr/bin/file'}
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return {'status': 'unavailable', 'problem': str(error)[:1024]}


def installed_candidate():
    if not INSTALL.exists():
        return None
    before = revision(INSTALL)
    if before[2] > 16384:
        raise ValueError('The optional signature identifier installation record is invalid.')
    value = json.loads(INSTALL.read_text())
    if not isinstance(value, dict) or revision(INSTALL) != before:
        raise ValueError('The optional signature identifier installation record is invalid.')
    return value


def pinned(path, expected, maximum):
    if not isinstance(path, str) or not Path(path).is_absolute() or not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
        raise ValueError('The optional signature identifier has no verified pinned installation.')
    before = revision(path)
    if before[2] > maximum:
        raise ValueError('The optional signature identifier exceeds its installation size limit.')
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        for block in iter(lambda: source.read(1024 ** 2), b''):
            digest.update(block)
    if digest.hexdigest() != expected or revision(path) != before:
        raise ValueError('The optional signature identifier or signature data changed; re-verification is required.')
    return before


def signature_evidence(path, install, runner):
    if install is None:
        return {'status': 'not_installed', 'problem': 'Optional Siegfried and pinned signature data are not installed. The existing system identifier still runs.'}
    try:
        binary, signature = install.get('binary'), install.get('signature')
        binary_before = pinned(binary, install.get('binary_sha256'), 64 * 1024 ** 2)
        signature_before = pinned(signature, install.get('signature_sha256'), 128 * 1024 ** 2)
        if not os.access(binary, os.X_OK):
            raise ValueError('The optional signature identifier is not executable.')
        with tempfile.TemporaryDirectory(prefix='convert-flower-identify-') as home:
            answer = runner([binary, '-home', home, '-sig', signature, '-json', '-nr', '-multi', '1', '--', str(path)])
        if answer['code']:
            raise ValueError('The optional signature identifier could not finish: ' + answer['err'][-400:])
        output = json.loads(answer['out'])
        files = output.get('files')
        if not isinstance(files, list) or len(files) != 1 or files[0].get('filename') != str(path) or files[0].get('errors'):
            raise ValueError('The optional signature identifier returned incomplete file evidence.')
        matches = files[0].get('matches')
        if not isinstance(matches, list) or len(matches) > 256:
            raise ValueError('The optional signature identifier returned no bounded match list.')
        rows = []
        for match in matches:
            if not isinstance(match, dict):
                raise ValueError('The optional signature identifier returned unreadable matches.')
            row = {key: str(match.get(key) or '')[:2048] for key in ('ns', 'id', 'format', 'version', 'mime', 'basis', 'warning')}
            # PRONOM also returns filename-only possibilities. They are useful
            # context, but must never become a second vote about file contents.
            basis = [part.strip().lower() for part in row['basis'].split(';') if part.strip()]
            filename_only = 'match on extension only' in row['warning'].lower() or \
                (bool(basis) and all(part.startswith('extension match ') for part in basis))
            row['evidence'] = 'filename_only' if filename_only else 'contents' if basis else 'unknown'
            rows.append(row)
        if revision(binary) != binary_before or revision(signature) != signature_before:
            raise ValueError('The optional identifier installation changed during reading.')
        known = [row for row in rows if row['id'] and row['id'].upper() != 'UNKNOWN']
        content_matches = [row for row in known if row['evidence'] == 'contents']
        filename_matches = [row for row in known if row['evidence'] == 'filename_only']
        return {'status': 'ambiguous' if len(content_matches) > 1 else 'identified' if content_matches else 'extension_only' if filename_matches else 'unknown',
                'matches': rows, 'families': sorted({family(row['mime']) for row in content_matches if family(row['mime'])}),
                'signature_sha256': install['signature_sha256'], 'binary_sha256': install['binary_sha256'],
                'source': 'pinned Siegfried signatures'}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError) as error:
        return {'status': 'incomplete', 'problem': str(error)[:1024]}


def inspect(path, *, signature_install=None, runner=command):
    if not isinstance(path, str) or not path or '\x00' in path:
        raise ValueError('Choose an existing local file.')
    path = Path(os.path.abspath(os.path.expanduser(path)))
    before = revision(path)
    if before[2] > MAX_SOURCE:
        raise ValueError('File identification is limited to 512 MiB; choose a smaller file.')
    started = time.monotonic()
    extension = path.suffix.lower().lstrip('.')
    hint = next((kind for kind, values in EXTENSIONS.items() if extension in values), None)
    system = system_evidence(path, runner)
    try:
        install = installed_candidate() if signature_install is None else signature_install
        candidate = signature_evidence(path, install, runner)
    except (OSError, ValueError) as error:
        candidate = {'status': 'incomplete', 'problem': str(error)[:1024]}
    if revision(path) != before:
        raise ValueError('The file changed during identification; no current identification was claimed. Read it again after writing stops.')
    families = set(candidate.get('families', []))
    if system.get('family'):
        families.add(system['family'])
    disagreements, uncertainties = [], []
    if len(families) > 1:
        disagreements.append('The content identifiers disagree about the file family: ' + ', '.join(sorted(families)) + '.')
    if hint and families and hint not in families:
        if extension in CONTAINER_DOCUMENTS and families == {'archive'}:
            uncertainties.append('A ZIP container was identified, but the named document structure was not confirmed.')
        else:
            disagreements.append('The .' + extension + ' extension suggests ' + hint + ', but detected contents suggest ' + ', '.join(sorted(families)) + '.')
    if not extension:
        uncertainties.append('The file has no extension; the filename supplies no format evidence.')
    if candidate['status'] in ('ambiguous', 'unknown', 'incomplete'):
        uncertainties.append('Siegfried evidence is ' + candidate['status'] + '; it does not settle the file type.')
    if candidate['status'] == 'extension_only':
        uncertainties.append('Siegfried matched only the filename extension; it did not identify the file contents.')
    if not before[2]:
        uncertainties.append('The file is empty; no usable content or valid format was established.')
    status = 'disagreement' if disagreements else 'ambiguous' if len(families) > 1 or candidate['status'] == 'ambiguous' or (extension in CONTAINER_DOCUMENTS and families == {'archive'}) else 'identified' if families else 'unknown'
    summary = 'File contents suggest ' + ', '.join(sorted(families)) + '.' if families else 'The available identifiers did not establish a file family.'
    if disagreements:
        summary = 'File type needs review. ' + disagreements[0]
    elif status == 'ambiguous':
        summary = 'File type remains ambiguous. ' + (uncertainties[0] if uncertainties else summary)
    elif not before[2]:
        summary = 'This file is empty; no usable file format was established.'
    return {'status': status, 'path': str(path), 'bytes': before[2], 'extension': extension,
            'extension_hint': hint, 'content_families': sorted(families), 'disagreements': disagreements,
            'uncertainties': uncertainties, 'system_file': system, 'siegfried': candidate,
            'summary': summary, 'elapsed_seconds': time.monotonic() - started,
            'source_unchanged': True, 'content_decoded': False, 'integrity_verified': False,
            'limit': 'Identification evidence only. File completeness, safety and successful decoding are not verified. Existing format-specific decoders decide whether a requested conversion can read the content. No conversion, archive expansion, renaming, installation or download was performed.'}


def run(args):
    try:
        if not isinstance(args, dict):
            raise ValueError('Choose one file to identify.')
        return inspect(args.get('path'))
    except (OSError, ValueError) as error:
        return {'problem': str(error)}
