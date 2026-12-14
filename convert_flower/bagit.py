"""BagIt handoffs on owned copies; reused Library of Congress engine, no server."""
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

VENDOR = Path(__file__).with_name('bagit_vendor')
MAX_BYTES = 512 * 1024 * 1024
MAX_ENTRIES = 10000
RESERVE = 6 * 1024**3


def directory(path):
    """Hold every parent without following path aliases."""
    path = Path(path).absolute()
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in path.parts[1:]:
            nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def snapshot(source, destination, maximum=MAX_BYTES):
    """Copy only regular payloads from held no-follow descriptors, with bounds."""
    source = Path(source).expanduser().absolute()
    parent = directory(source.parent)
    records, total = [], 0
    started = time.monotonic()

    def copy(parent_fd, name, out, relative, depth=0):
        nonlocal total
        if depth > 64 or len(records) >= MAX_ENTRIES or time.monotonic() - started > 180:
            raise ValueError('Bag input exceeds its entry, depth or time limit.')
        before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        mode = stat.S_IMODE(before.st_mode) & 0o777
        if stat.S_ISLNK(before.st_mode) or not (stat.S_ISREG(before.st_mode) or stat.S_ISDIR(before.st_mode)):
            raise ValueError('Bag handoffs refuse symlinks, devices, sockets and other special files.')
        flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if stat.S_ISDIR(before.st_mode) else 0)
        fd = os.open(name, flags, dir_fd=parent_fd)
        try:
            opened = os.fstat(fd)
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise ValueError('A bag input changed during opening.')
            record = {'path': relative, 'kind': 'directory' if stat.S_ISDIR(opened.st_mode) else 'file', 'mode': mode}
            records.append(record)
            if stat.S_ISDIR(opened.st_mode):
                out.mkdir(mode=0o700)
                for child in sorted(os.listdir(fd)):
                    if '\n' in child or '\r' in child or '\\' in child:
                        raise ValueError('A filename cannot be represented safely in this BagIt handoff.')
                    copy(fd, child, out / child, relative + '/' + child, depth + 1)
            else:
                if total + opened.st_size > maximum or shutil.disk_usage(destination.parent).free < RESERVE + opened.st_size:
                    raise ValueError('Bag input exceeds 512 MiB or would cross the 6 GiB reserve.')
                h = hashlib.sha256(); amount = 0
                with out.open('xb') as target:
                    while True:
                        block = os.read(fd, 256 * 1024)
                        if not block:
                            break
                        if total + len(block) > maximum or time.monotonic() - started > 180:
                            raise ValueError('Bag input changed or exceeded its size/time limit.')
                        target.write(block); h.update(block); amount += len(block); total += len(block)
                    target.flush(); os.fsync(target.fileno())
                after = os.fstat(fd)
                if amount != opened.st_size or (after.st_size, after.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns):
                    raise ValueError('A bag input changed while its bytes were being copied.')
                record.update(bytes=amount, sha256=h.hexdigest())
        finally:
            os.close(fd)

    try:
        copy(parent, source.name, destination, source.name)
    finally:
        os.close(parent)
    return records, total


def engine(path, validate=False):
    notice = json.loads((VENDOR / 'NOTICE.json').read_text())
    program = VENDOR / 'bagit.py'
    if program.is_symlink() or hashlib.sha256(program.read_bytes()).hexdigest() != notice['adapted_bagit_py_sha256']:
        raise ValueError('The pinned BagIt source changed.')
    args = [sys.executable, '-I', '-B', str(program), '--quiet', '--processes', '1']
    args += ['--validate'] if validate else ['--sha256', '--sha512']
    done = subprocess.run(args + [str(path)], capture_output=True, text=True, timeout=180)
    if done.returncode:
        raise ValueError('BagIt validation/creation failed: ' + (done.stderr or done.stdout or 'no details')[-600:])


def restore_modes(root, records):
    for row in sorted(records, key=lambda x: x['path'].count('/'), reverse=True):
        target = root / row['path']
        if target.is_symlink():
            raise ValueError('A payload link appeared during bagging.')
        target.chmod(row['mode'])


def check_source_metadata(bag):
    """Our additional receipt covers rwx modes and empty directories as well."""
    metadata = bag / 'data/source-metadata.json'
    if not metadata.exists():
        return False
    if metadata.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('The source-preservation metadata is too large.')
    rows = json.loads(metadata.read_text())['payload_records']
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise ValueError('Invalid source-preservation metadata.')
    expected = {}
    for row in rows:
        name = row['path']; parts = name.split('/') if isinstance(name, str) else []
        if not parts or any(x in ('', '.', '..') for x in parts) or '\\' in name or name.startswith('/') or name in expected:
            raise ValueError('Unsafe or duplicate source-preservation path.')
        if row['kind'] not in ('file', 'directory') or type(row['mode']) is not int or not 0 <= row['mode'] <= 0o777:
            raise ValueError('Invalid source-preservation file type or mode.')
        expected[name] = row
    actual = {}
    root = bag / 'data/files'
    for path in root.rglob('*'):
        info = path.lstat()
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise ValueError('An unsafe payload type appeared in the bag.')
        row = {'path': path.relative_to(root).as_posix(), 'mode': stat.S_IMODE(info.st_mode) & 0o777,
               'kind': 'file' if stat.S_ISREG(info.st_mode) else 'directory'}
        if row['kind'] == 'file':
            h = hashlib.sha256()
            with path.open('rb') as data:
                for block in iter(lambda: data.read(256 * 1024), b''):
                    h.update(block)
            row.update(bytes=info.st_size, sha256=h.hexdigest())
        actual[row['path']] = row
    if actual != expected:
        raise ValueError('The bag does not match its recorded source bytes, modes or empty directories.')
    return True


def publish(stage, parent, stem):
    """Darwin exclusive directory rename; an existing destination is never owned."""
    libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
    rename = libc.renameatx_np
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    source_parent = directory(stage.parent); target_parent = directory(parent)
    try:
        for n in range(1, 10001):
            name = stem + ('' if n == 1 else ' ' + str(n))
            if rename(source_parent, os.fsencode(stage.name), target_parent, os.fsencode(name), 4) == 0:
                return parent / name
            error = ctypes.get_errno()
            if error not in (errno.EEXIST, errno.ENOTEMPTY):
                raise OSError(error, os.strerror(error))
        raise ValueError('Too many existing bag output names.')
    finally:
        os.close(source_parent); os.close(target_parent)


def run(args):
    source = Path(str(args.get('path') or '')).expanduser().absolute()
    if not str(args.get('path') or ''):
        raise ValueError('Choose the exact local file or folder to package or validate.')
    action = args.get('action', 'bag')
    if any(x in source.name for x in ('\n', '\r', '\\')):
        raise ValueError('The source filename cannot be represented safely in this handoff.')
    if action not in ('bag', 'validate_bag'):
        raise ValueError('BagIt actions are bag or validate_bag.')
    # Hold the source parent before creating any staging directory.
    held = directory(source.parent); os.close(held)
    if source.is_symlink() or not source.exists():
        raise ValueError('Choose a regular local file or folder, not an alias.')
    if action == 'validate_bag':
        if not source.is_dir() or (source / 'fetch.txt').exists():
            raise ValueError('Choose a complete local bag. Remote fetch manifests are not supported.')
        with tempfile.TemporaryDirectory(prefix='.flower-bag-check-', dir=source.parent) as temp:
            copied = Path(temp) / source.name
            records, total = snapshot(source, copied)
            restore_modes(Path(temp), records)
            engine(copied, validate=True)
            source_metadata_checked = check_source_metadata(copied)
        return {'status': 'completed', 'kind': 'bag validation', 'valid': True, 'path': str(source),
                'payload_and_tag_checksums_verified': True, 'snapshot_bytes': total,
                'source_modes_and_empty_directories_verified': source_metadata_checked,
                'answer': 'Complete local BagIt manifests and payload bytes verified. The supplied bag was unchanged.',
                'limits': 'Byte integrity does not establish that all external project dependencies were supplied or that a project plays.'}
    with tempfile.TemporaryDirectory(prefix='.flower-bag-create-', dir=source.parent) as temp:
        stage = Path(temp) / 'bag'; stage.mkdir(mode=0o700)
        files = stage / 'files'; files.mkdir(mode=0o700)
        records, total = snapshot(source, files / source.name, maximum=480 * 1024 * 1024)
        metadata = {'source_name': source.name, 'payload_records': records,
                    'preserved': 'file bytes, relative hierarchy and rwx mode bits; original untouched',
                    'not_preserved_or_proven': 'ACLs, extended attributes/resource forks, external project dependencies, plugin availability or playback'}
        (stage / 'source-metadata.json').write_text(json.dumps(metadata, ensure_ascii=True, indent=2) + '\n')
        engine(stage)
        restore_modes(stage / 'data/files', records)
        engine(stage, validate=True)
        check_source_metadata(stage)
        target = publish(stage, source.parent, source.name + ' BagIt')
    return {'status': 'completed', 'kind': 'BagIt package', 'path': str(target), 'output': str(target),
            'outputs': [str(target)], 'source': str(source), 'original_unchanged': True,
            'payload_source_files': sum(r['kind'] == 'file' for r in records), 'payload_source_bytes': total,
            'checksums': ['sha256', 'sha512'], 'validated': True, 'bagit_version': '0.97',
            'engine': 'Library of Congress bagit-python 1.9.0, pinned CC0/Public Domain drop-in source',
            'answer': 'Created and fully checksum-validated a new BagIt copy: ' + target.name + '. Original unchanged.',
            'limits': metadata['not_preserved_or_proven']}
