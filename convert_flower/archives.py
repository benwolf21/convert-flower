"""Convert Flower's local archive actions; originals are never modified."""
import bz2
import ctypes as C
import ctypes.util
import io
import hashlib
import importlib.util
import json
import lzma
import os
import posixpath
from pathlib import Path, PurePosixPath
import shutil
import stat
import struct
import unicodedata
import zipfile
import subprocess
import sys
import tempfile
import time
import zlib

NAME = "archives"


ARCHIVE_ENDINGS = ('.tar.gz', '.tar.bz2', '.tar.xz', '.tar.zstd', '.tar.zst', '.zip', '.rar', '.7z', '.tar', '.gzip', '.gz', '.tgz', '.tbz2', '.txz', '.tzst', '.bz2', '.xz', '.zst', '.zstd')
FORMATS = {'zip': ('ZIP', '.zip'), '7z': ('7Z', '.7z'), 'tar': ('TAR', '.tar'), 'gzip': ('GZIP', '.tar.gz'), 'zstd': ('Zstandard', '.tar.zst'), 'rar': ('RAR', '.rar')}


def archive_name(path):
    name = path.name
    for ending in ARCHIVE_ENDINGS:
        if name.lower().endswith(ending):
            return name[:-len(ending)] or 'Archive'
    return path.stem if path.is_file() else name


def is_archive(path):
    return path.is_file() and path.name.lower().endswith(ARCHIVE_ENDINGS)


def library(zstandard=False):
    name = '/usr/lib/libarchive.dylib' if sys.platform == 'darwin' else C.util.find_library('archive')
    if zstandard and sys.platform == 'darwin':
        name = '/opt/homebrew/opt/libarchive/lib/libarchive.dylib'
        if not Path(name).is_file(): raise ValueError('Zstandard needs an installed libarchive with libzstd support.')
    lib = C.CDLL(name)
    specs = {
        'archive_read_new': (C.c_void_p, []), 'archive_write_new': (C.c_void_p, []),
        'archive_entry_new': (C.c_void_p, []),
        'archive_read_support_filter_all': (C.c_int, [C.c_void_p]),
        'archive_read_support_format_all': (C.c_int, [C.c_void_p]),
        'archive_read_support_format_raw': (C.c_int, [C.c_void_p]),
        'archive_read_open_filename': (C.c_int, [C.c_void_p, C.c_char_p, C.c_size_t]),
        'archive_read_next_header': (C.c_int, [C.c_void_p, C.POINTER(C.c_void_p)]),
        'archive_read_data': (C.c_ssize_t, [C.c_void_p, C.c_void_p, C.c_size_t]),
        'archive_read_free': (C.c_int, [C.c_void_p]),
        'archive_error_string': (C.c_char_p, [C.c_void_p]),
        'archive_format_name': (C.c_char_p, [C.c_void_p]),
        'archive_filter_count': (C.c_int, [C.c_void_p]),
        'archive_filter_name': (C.c_char_p, [C.c_void_p, C.c_int]),
        'archive_entry_pathname_utf8': (C.c_char_p, [C.c_void_p]),
        'archive_entry_symlink_utf8': (C.c_char_p, [C.c_void_p]),
        'archive_entry_hardlink_utf8': (C.c_char_p, [C.c_void_p]),
        'archive_entry_filetype': (C.c_uint, [C.c_void_p]),
        'archive_entry_size': (C.c_int64, [C.c_void_p]),
        'archive_entry_perm': (C.c_int, [C.c_void_p]),
        'archive_entry_free': (None, [C.c_void_p]),
        'archive_entry_set_pathname_utf8': (None, [C.c_void_p, C.c_char_p]),
        'archive_entry_set_filetype': (None, [C.c_void_p, C.c_uint]),
        'archive_entry_set_perm': (None, [C.c_void_p, C.c_int]),
        'archive_entry_set_size': (None, [C.c_void_p, C.c_int64]),
        'archive_entry_set_symlink_utf8': (None, [C.c_void_p, C.c_char_p]),
        'archive_write_set_format_zip': (C.c_int, [C.c_void_p]),
        'archive_write_set_format_7zip': (C.c_int, [C.c_void_p]),
        'archive_write_set_format_pax_restricted': (C.c_int, [C.c_void_p]),
        'archive_write_add_filter_gzip': (C.c_int, [C.c_void_p]),
        'archive_write_open_filename': (C.c_int, [C.c_void_p, C.c_char_p]),
        'archive_write_header': (C.c_int, [C.c_void_p, C.c_void_p]),
        'archive_write_data': (C.c_ssize_t, [C.c_void_p, C.c_void_p, C.c_size_t]),
        'archive_write_close': (C.c_int, [C.c_void_p]),
        'archive_write_free': (C.c_int, [C.c_void_p]),
    }
    for name, (result, args) in specs.items():
        fn = getattr(lib, name); fn.restype = result; fn.argtypes = args
    if hasattr(lib, 'archive_write_add_filter_zstd'):
        lib.archive_write_add_filter_zstd.restype = C.c_int
        lib.archive_write_add_filter_zstd.argtypes = [C.c_void_p]
    return lib


def checked(lib, handle, result):
    if result < 0:
        message = lib.archive_error_string(handle)
        raise ValueError(message.decode('utf-8', 'replace') if message else 'The archive could not be processed.')
    return result


def safe_member(name):
    name = name.replace('\\', '/')
    if '\x00' in name or name.startswith('/') or (len(name) > 1 and name[1] == ':'):
        raise ValueError('The archive contains an unsafe file path.')
    parts = PurePosixPath(name).parts
    if '..' in parts:
        raise ValueError('The archive contains a path outside its folder.')
    return Path(*[part for part in parts if part not in ('', '.')])


def validate_zip_directory(source, max_entries):
    """A local-header stream is salvageable, not a complete ZIP. Require its directory.

    Validate size bounds before asking the existing stdlib reader to parse a central
    directory, so truncated ZIPs do not become successful partial extractions.
    """
    if source.suffix.lower() != '.zip':
        return
    problem = 'The ZIP archive is incomplete or has an invalid central directory.'
    with source.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        stream.seek(max(0, size - 65557))
        tail = stream.read(65557)
        index = tail.rfind(b'PK\x05\x06')
        if index < 0 or index + 22 > len(tail):
            raise ValueError(problem)
        _, disk, directory_disk, disk_count, count, directory_size, offset, comment = struct.unpack_from('<4s4H2IH', tail, index)
        if index + 22 + comment != len(tail) or disk or directory_disk or disk_count != count:
            raise ValueError(problem)
        end_offset = max(0, size - 65557) + index
        if count == 65535 or directory_size == 0xffffffff or offset == 0xffffffff:
            if end_offset < 20:
                raise ValueError(problem)
            stream.seek(end_offset - 20)
            locator = stream.read(20)
            if len(locator) != 20 or locator[:4] != b'PK\x06\x07':
                raise ValueError(problem)
            _, disk, zip64_offset, disks = struct.unpack('<4sIQI', locator)
            if disk or disks != 1 or zip64_offset + 56 > end_offset - 20:
                raise ValueError(problem)
            stream.seek(zip64_offset)
            record = stream.read(56)
            if record[:4] != b'PK\x06\x06' or len(record) != 56:
                raise ValueError(problem)
            _, record_size, _, _, disk, directory_disk, disk_count, count, directory_size, offset = struct.unpack('<4sQHHIIQQQQ', record)
            if disk or directory_disk or disk_count != count or record_size < 44 or zip64_offset + record_size + 12 != end_offset - 20:
                raise ValueError(problem)
            end_offset = zip64_offset
        if count > max_entries:
            raise ValueError('The archive contains too many entries to extract safely.')
        if directory_size > 64 * 1024 * 1024 or offset + directory_size > end_offset:
            raise ValueError('The ZIP central directory exceeds its safe bounds.')
    try:
        with zipfile.ZipFile(source) as package:
            infos = package.infolist()
            if len(infos) != count or any(info.flag_bits & 1 for info in infos):
                raise ValueError('Encrypted ZIP entries are not supported by this archive path.')
    except zipfile.BadZipFile as error:
        raise ValueError(problem) from error


def manifest_key(path):
    return unicodedata.normalize('NFC', path.as_posix())


def tree_manifest(root, *, max_entries=100_000, max_bytes=8 * 1024**3,
                  max_file_bytes=4 * 1024**3, max_depth=64, max_seconds=300):
    """Hash regular files without following links; refuse unbounded/special input."""
    result, total, started = {}, 0, time.monotonic()
    def visit(folder, depth):
        nonlocal total
        if depth > max_depth:
            raise ValueError('The archive folders are nested too deeply.')
        for item in sorted(folder.iterdir(), key=lambda path: path.name):
            if time.monotonic() - started > max_seconds:
                raise ValueError('The archive exceeded the verification time limit.')
            relative = item.relative_to(root); key = manifest_key(relative)
            if key in result or len(result) >= max_entries:
                raise ValueError('Archive paths conflict or exceed the entry limit.')
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode):
                result[key] = {'kind': 'link', 'target': os.readlink(item).replace('\\', '/')}
            elif stat.S_ISDIR(info.st_mode):
                result[key] = {'kind': 'directory'}; visit(item, depth + 1)
            elif stat.S_ISREG(info.st_mode):
                digest, amount = hashlib.sha256(), 0
                with item.open('rb') as stream:
                    for block in iter(lambda: stream.read(256 * 1024), b''):
                        amount += len(block); total += len(block)
                        if amount > max_file_bytes or total > max_bytes or time.monotonic() - started > max_seconds:
                            raise ValueError('Archive input exceeds its verification size or time limit.')
                        digest.update(block)
                result[key] = {'kind': 'file', 'bytes': amount, 'sha256': digest.hexdigest()}
            else:
                raise ValueError('This archive source contains an unsupported special entry.')
    visit(Path(root), 1)
    return result


def report_module():
    spec = importlib.util.spec_from_file_location('flower_preservation', Path(__file__).with_name('report.py'))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def archive_contract(source_file, output_file, manifest, action):
    return {'version': 1, 'scope': 'Archive paths, regular-file payload bytes and symbolic-link targets only',
            'operation': action, 'source_file': source_file, 'output_file': output_file,
            'properties': {'member_payloads': {'result': 'kept', 'evidence': 'Decoded member SHA256 and byte counts compared with the independently read output tree'},
                           'member_paths_and_links': {'result': 'kept', 'evidence': 'Normalized relative paths, entry kinds and symbolic-link targets compared'}},
            'member_manifest': manifest,
            'expected_changes': ['Archive container/compression can change when creating or repackaging.', 'Hard-link relationships may become independent files.'],
            'not_verified': ['timestamps', 'extended_attributes', 'ownership', 'ACLs', 'hard_link_identity', 'directory_permissions', 'all_metadata', 'application_open_or_playback']}


def validate_rar5_headers(source, check_time):
    """Check plain RAR5 framing; libarchive can mistake a cut header for EOF.

    Header sizes, CRC coverage and data extents follow rarlab.com/technote.htm.
    This does not decode payloads or validate encrypted headers or RAR4.
    """
    problem = 'The RAR5 archive is incomplete or has a damaged header.'

    def vint(stream, limit=10):
        value = 0
        encoded = bytearray()
        for index in range(limit):
            byte = stream.read(1)
            if not byte:
                raise ValueError(problem)
            encoded.extend(byte)
            value |= (byte[0] & 0x7f) << (7 * index)
            if not byte[0] & 0x80:
                if value >= 1 << 64:
                    raise ValueError(problem)
                return value, encoded
        raise ValueError(problem)

    with source.open('rb') as stream:
        if stream.read(8) != b'Rar!\x1a\x07\x01\x00':
            return
        size = os.fstat(stream.fileno()).st_size
        while True:
            check_time()
            checksum = stream.read(4)
            if len(checksum) != 4:
                raise ValueError(problem)
            header_size, encoded = vint(stream, 3)  # RAR5 headers are at most 2 MiB.
            header = stream.read(header_size)
            if len(header) != header_size or zlib.crc32(encoded + header) != int.from_bytes(checksum, 'little'):
                raise ValueError(problem)
            fields = io.BytesIO(header)
            kind, _ = vint(fields)
            flags, _ = vint(fields)
            extra_size = vint(fields)[0] if flags & 1 else 0
            data_size = vint(fields)[0] if flags & 2 else 0
            if extra_size > header_size - fields.tell() or stream.tell() + data_size > size:
                raise ValueError(problem)
            if kind == 4:  # Subsequent headers are encrypted; defer to the decoder.
                return
            if kind == 5:
                vint(fields)  # The end marker must include its end-of-archive flags.
                return
            stream.seek(data_size, os.SEEK_CUR)


def unpack_raw_stream(source, destination, check_time, max_bytes, max_file_bytes, manifest=None):
    kind = source.suffix.lower()
    opener = bz2.open if kind == '.bz2' else lzma.open
    name = source.name.rsplit('.', 1)[0] or 'Extracted file'
    target = destination / safe_member(name)
    expanded = 0; digest = hashlib.sha256()
    with opener(source, 'rb') as reader, target.open('xb') as output:
        while True:
            check_time()
            try:
                block = reader.read(256 * 1024)
            except (EOFError, OSError, lzma.LZMAError) as error:
                raise ValueError('The compressed stream is incomplete or damaged.') from error
            if not block:
                break
            expanded += len(block)
            if expanded > max_bytes or expanded > max_file_bytes:
                raise ValueError('The archive exceeds the expanded-size limit.')
            if len(block) + 64 * 1024 * 1024 > shutil.disk_usage(destination).free:
                raise ValueError('There is not enough free space to extract this file.')
            digest.update(block); output.write(block)
    if manifest is not None:
        expected = {manifest_key(target.relative_to(destination)): {'kind': 'file', 'bytes': expanded, 'sha256': digest.hexdigest()}}
        if tree_manifest(destination) != expected:
            raise ValueError('The extracted file did not match the decoded compressed stream.')
        manifest.update(expected)
    return 1


def unpack(source, destination, *, max_entries=100_000, max_bytes=8 * 1024**3,
           max_file_bytes=4 * 1024**3, max_depth=64, max_seconds=300, manifest=None,
           directory_modes=None, restore_directory_modes=True):
    if any(value <= 0 for value in (max_entries, max_bytes, max_file_bytes, max_depth, max_seconds)):
        raise ValueError('Archive extraction limits must be positive.')
    started = time.monotonic()
    entries_seen = 0
    expanded = 0

    def check_time():
        if time.monotonic() - started > max_seconds:
            raise ValueError('The archive exceeded the extraction time limit.')

    validate_zip_directory(source, max_entries)
    if source.suffix.lower() in ('.bz2', '.xz') and not source.name.lower().endswith(('.tar.bz2', '.tar.xz')):
        return unpack_raw_stream(source, destination, check_time, max_bytes, max_file_bytes, manifest)
    validate_rar5_headers(source, check_time)
    lib = library(source.suffix.lower() in ('.zst', '.zstd', '.tzst')); reader = lib.archive_read_new()
    if not reader:
        raise ValueError('The archive reader could not start.')
    count = 0; buffer = C.create_string_buffer(256 * 1024); hardlinks = []
    directory_modes = {} if directory_modes is None else directory_modes
    expected_manifest = {}
    def record(relative, value):
        # A TAR root-directory header describes the extraction container itself;
        # tree manifests contain descendants, so it is not a separate member path.
        if not relative.parts and value == {'kind': 'directory'}:
            return
        for parent in reversed(relative.parents):
            if str(parent) != '.': expected_manifest.setdefault(manifest_key(parent), {'kind': 'directory'})
        key = manifest_key(relative)
        if key in expected_manifest and not (value == expected_manifest[key] == {'kind': 'directory'}):
            raise ValueError('The archive contains conflicting normalized paths.')
        expected_manifest[key] = value
    try:
        checked(lib, reader, lib.archive_read_support_filter_all(reader))
        raw_file = source.suffix.lower() in ('.gz', '.gzip', '.zst', '.zstd') and not source.name.lower().endswith(('.tar.gz','.tar.gzip','.tar.zst','.tar.zstd'))
        if raw_file:
            checked(lib, reader, lib.archive_read_support_format_raw(reader))
        else:
            checked(lib, reader, lib.archive_read_support_format_all(reader))
        checked(lib, reader, lib.archive_read_open_filename(reader, os.fsencode(source), 65536))
        expected_filter = 'zstd' if source.suffix.lower() in ('.zst','.zstd','.tzst') else 'gzip' if source.suffix.lower() in ('.gz','.gzip','.tgz') else None
        filters = {(lib.archive_filter_name(reader,index) or b'').decode('ascii','replace') for index in range(lib.archive_filter_count(reader))}
        if expected_filter and expected_filter not in filters:
            raise ValueError('The file does not contain the expected ' + expected_filter + ' compression.')
        while True:
            check_time()
            entry = C.c_void_p(); status = lib.archive_read_next_header(reader, C.byref(entry))
            if status == 1:
                break
            checked(lib, reader, status)
            entries_seen += 1
            if entries_seen > max_entries:
                raise ValueError('The archive contains too many entries to extract safely.')
            raw = lib.archive_entry_pathname_utf8(entry)
            if raw is None:
                raise ValueError('An archive file name could not be read.')
            name = raw.decode('utf-8')
            if (lib.archive_format_name(reader) or b'').lower() == b'raw':
                name = source.name.rsplit('.', 1)[0] or 'Extracted file'
            relative = safe_member(name); target = destination / relative
            if len(relative.parts) > max_depth:
                raise ValueError('The archive folders are nested too deeply.')
            kind = lib.archive_entry_filetype(entry)
            root = destination.resolve()
            if not target.resolve().is_relative_to(root):
                raise ValueError('The archive contains a link outside its folder.')
            link = lib.archive_entry_symlink_utf8(entry)
            hard = lib.archive_entry_hardlink_utf8(entry)
            if link:
                link = link.decode('utf-8').replace('\\', '/')
                if link.startswith('/') or (len(link) > 1 and link[1] == ':') or not (target.parent / link).resolve().is_relative_to(root):
                    raise ValueError('The archive contains a link outside its folder.')
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(link)
                record(relative, {'kind': 'link', 'target': link})
                continue
            if hard:
                hardlinks.append((target, destination / safe_member(hard.decode('utf-8'))))
                continue
            if kind == stat.S_IFDIR:
                target.mkdir(parents=True, exist_ok=True)
                directory_modes[target] = lib.archive_entry_perm(entry) & 0o777
                record(relative, {'kind': 'directory'})
                continue
            if kind != stat.S_IFREG or str(relative) == '.':
                raise ValueError('This archive contains an unsupported special entry.')
            expected = max(0, lib.archive_entry_size(entry))
            if expected > max_file_bytes or expanded + expected > max_bytes:
                raise ValueError('The archive exceeds the expanded-size limit.')
            if expected + 64 * 1024 * 1024 > shutil.disk_usage(destination).free:
                raise ValueError('There is not enough free space to extract this file.')
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as output:
                file_bytes = 0; digest = hashlib.sha256()
                while True:
                    check_time()
                    amount = checked(lib, reader, lib.archive_read_data(reader, buffer, len(buffer)))
                    if not amount:
                        break
                    file_bytes += amount
                    expanded += amount
                    if file_bytes > max_file_bytes or expanded > max_bytes:
                        raise ValueError('The archive exceeds the expanded-size limit.')
                    block = buffer.raw[:amount]
                    digest.update(block); output.write(block)
            if (lib.archive_format_name(reader) or b'').lower() != b'raw' and file_bytes != expected:
                raise ValueError('An archive member is incomplete or has an unexpected payload size.')
            record(relative, {'kind': 'file', 'bytes': file_bytes, 'sha256': digest.hexdigest()})
            mode = lib.archive_entry_perm(entry) & 0o777
            if mode:
                target.chmod(mode)
            count += 1
        for target, original in hardlinks:
            if not original.resolve().is_relative_to(destination.resolve()) or not original.is_file() or original.is_symlink():
                raise ValueError('An archive hard link could not be resolved inside its folder.')
            target.parent.mkdir(parents=True, exist_ok=True)
            os.link(original, target)
            value = expected_manifest.get(manifest_key(original.relative_to(destination)))
            if value is None or value['kind'] != 'file':
                raise ValueError('An archive hard link has no verified file payload.')
            record(target.relative_to(destination), dict(value))
            count += 1
        if manifest is not None:
            actual = tree_manifest(destination, max_entries=max_entries, max_bytes=max_bytes, max_file_bytes=max_file_bytes, max_depth=max_depth, max_seconds=max_seconds)
            if actual != expected_manifest:
                raise ValueError('The extracted tree did not match the decoded archive members.')
            manifest.update(expected_manifest)
        # Restrictive parent modes must not prevent extraction of children or
        # independent payload readback. Internal repack staging defers chmod,
        # while its writer retains the recorded directory modes in its headers.
        for target, mode in sorted(directory_modes.items(), key=lambda item: len(item[0].parts), reverse=True):
            if target.is_symlink() or not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError('An archive directory mode targets an unsafe link.')
            if restore_directory_modes:
                target.chmod(mode)
        return count
    finally:
        lib.archive_read_free(reader)


def reserve(parent, name, suffix='', directory=False):
    for index in range(1, 100000):
        target = parent / (name + ('' if index == 1 else ' ' + str(index)) + suffix)
        try:
            if directory:
                target.mkdir()
            else:
                with target.open('xb'):
                    pass
            return target
        except FileExistsError:
            continue
    raise ValueError('Could not choose an unused output name.')


def entries(roots):
    for root, name in roots:
        safe_member(name)
        if root.is_symlink():
            yield root, name, 'link'
        elif root.is_dir():
            yield root, name, 'directory'
            for child in sorted(root.iterdir(), key=lambda item: item.name):
                yield from entries([(child, name + '/' + child.name)])
        elif root.is_file():
            yield root, name, 'file'
        else:
            raise ValueError('A source file is missing or is not a regular file.')


def write_archive(roots, target, format, *, max_entries=100_000, max_bytes=8 * 1024**3, max_file_bytes=4 * 1024**3, max_seconds=300, directory_modes=None):
    lib = library(format == 'zstd'); writer = lib.archive_write_new(); count = 0
    started = time.monotonic(); total = 0; entry_count = 0
    if not writer:
        raise ValueError('The archive writer could not start.')
    try:
        setter = {'zip': lib.archive_write_set_format_zip, '7z': lib.archive_write_set_format_7zip,
                  'tar': lib.archive_write_set_format_pax_restricted, 'gzip': lib.archive_write_set_format_pax_restricted,
                  'zstd': lib.archive_write_set_format_pax_restricted}[format]
        checked(lib, writer, setter(writer))
        if format == 'gzip':
            checked(lib, writer, lib.archive_write_add_filter_gzip(writer))
        elif format == 'zstd':
            setter = getattr(lib, 'archive_write_add_filter_zstd', None)
            if setter is None: raise ValueError('This archive engine cannot write Zstandard.')
            checked(lib, writer, setter(writer))
        checked(lib, writer, lib.archive_write_open_filename(writer, os.fsencode(target)))
        for source, name, kind in entries(roots):
            entry_count += 1
            if entry_count > max_entries or time.monotonic() - started > max_seconds:
                raise ValueError('Archive creation exceeded its entry or time limit.')
            directory = kind == 'directory'; link = kind == 'link'
            info = source.lstat(); entry = lib.archive_entry_new()
            try:
                lib.archive_entry_set_pathname_utf8(entry, name.encode('utf-8'))
                lib.archive_entry_set_filetype(entry, stat.S_IFLNK if link else stat.S_IFDIR if directory else stat.S_IFREG)
                mode = (directory_modes or {}).get(source, stat.S_IMODE(info.st_mode)) if directory else stat.S_IMODE(info.st_mode)
                lib.archive_entry_set_perm(entry, mode & 0o777)
                lib.archive_entry_set_size(entry, 0 if directory or link else info.st_size)
                if link:
                    target = os.readlink(source).replace('\\', '/')
                    safe_member(posixpath.normpath(str(PurePosixPath(name).parent / target)))
                    lib.archive_entry_set_symlink_utf8(entry, target.encode('utf-8'))
                checked(lib, writer, lib.archive_write_header(writer, entry))
                if not directory and not link:
                    if info.st_size > max_file_bytes or total + info.st_size > max_bytes:
                        raise ValueError('Archive input exceeds its size limit.')
                    file_bytes = 0
                    with source.open('rb') as data:
                        while True:
                            block = data.read(256 * 1024)
                            if not block:
                                break
                            file_bytes += len(block); total += len(block)
                            if file_bytes > info.st_size or file_bytes > max_file_bytes or total > max_bytes or time.monotonic() - started > max_seconds:
                                raise ValueError('Archive input changed or exceeded its size or time limit.')
                            offset = 0
                            while offset < len(block):
                                piece = block[offset:]; buf = C.create_string_buffer(piece)
                                amount = checked(lib, writer, lib.archive_write_data(writer, buf, len(piece)))
                                if amount == 0:
                                    raise ValueError('The archive writer stopped before the file was complete.')
                                offset += amount
                    if file_bytes != info.st_size:
                        raise ValueError('An archive source changed while it was being read.')
                    count += 1
            finally:
                lib.archive_entry_free(entry)
        checked(lib, writer, lib.archive_write_close(writer))
        return count
    finally:
        lib.archive_write_free(writer)


def convert(source, action):
    source = Path(source).expanduser().absolute()
    if not source.exists() or source.is_symlink():
        raise ValueError('Choose an existing file or folder.')
    reports = report_module()
    source_file = reports.fingerprint(source) if source.is_file() else None
    if action == 'extract':
        if not is_archive(source):
            raise ValueError('Choose an archive to extract.')
        target = reserve(source.parent, archive_name(source) + ' (extracted)', directory=True)
        try:
            manifest = {}; count = unpack(source, target, manifest=manifest)
            if reports.fingerprint(source) != source_file:
                raise ValueError('The source archive changed during extraction.')
            # The report stays outside the extracted tree, whose content binding is its manifest.
            binding = {'kind': 'tree', 'manifest': manifest}
            contract = archive_contract(source_file, binding, manifest, action)
            report = reports.save_report(target, contract)
            return {'path': str(target), 'summary': 'Extracted %d files into %s. Payload bytes and paths checked; metadata and application use remain unchecked.' % (count, target.name),
                    'files': count, 'report': str(report), 'preservation': contract}
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            raise
    if action not in FORMATS:
        raise ValueError('Choose ZIP, 7Z, TAR, GZIP, Zstandard or Extract.')
    if action == 'rar':
        raise ValueError('RAR extraction and repackaging are available. Creating RAR requires a RAR writer.')
    title, suffix = FORMATS[action]
    target = reserve(source.parent, archive_name(source) + ' (' + title + ')', suffix)
    try:
        with tempfile.TemporaryDirectory(prefix='convert-flower-') as scratch:
            scratch = Path(scratch); contents = scratch / 'contents'; contents.mkdir()
            staged_directory_modes = {}
            if is_archive(source):
                unpack(source, contents, directory_modes=staged_directory_modes, restore_directory_modes=False)
                roots = [(item, item.name) for item in sorted(contents.iterdir())]
                expected = tree_manifest(contents)
            else:
                roots = [(source, source.name)]
                # Manifest the selected root without copying its contents or following symlinks.
                expected = tree_manifest(source) if source.is_dir() else {}
                expected = {manifest_key(Path(source.name) / key): value for key, value in expected.items()}
                expected[manifest_key(Path(source.name))] = {'kind': 'directory'} if source.is_dir() else dict(reports.fingerprint(source), kind='file')
            if staged_directory_modes:
                count = write_archive(roots, target, action, directory_modes=staged_directory_modes)
            else:
                count = write_archive(roots, target, action)
            verified = scratch / 'readback'; verified.mkdir()
            manifest = {}; unpack(target, verified, manifest=manifest, restore_directory_modes=False)
            if manifest != expected:
                raise ValueError('The written archive did not preserve the selected paths, links or file bytes.')
            if source_file is not None and reports.fingerprint(source) != source_file:
                raise ValueError('The source changed while creating the archive.')
            if source.is_dir():
                current = {manifest_key(Path(source.name) / key): value for key, value in tree_manifest(source).items()}
                current[manifest_key(Path(source.name))] = {'kind': 'directory'}
                if current != expected:
                    raise ValueError('The source folder changed while creating the archive.')
            contract = archive_contract(source_file, reports.fingerprint(target), manifest, action)
            report = reports.save_report(target, contract)
        return {'path': str(target), 'summary': 'Created %s with %d files. Payload bytes and paths checked; metadata and application use remain unchecked.' % (target.name, count),
                'files': count, 'report': str(report), 'preservation': contract}
    except Exception:
        target.unlink(missing_ok=True)
        raise


def run(args):
    try:
        if args.get("action") in ("bag", "validate_bag"):
            from . import bagit as convert_flower_preserves_bagit
            return convert_flower_preserves_bagit.run(args)
        result = convert(args["path"], args["action"])
        return dict(result, status="completed", output=result["path"], outputs=[result["path"], result["report"]])
    except (ValueError, KeyError, TypeError, OSError) as error:
        return {"status": "problem", "problem": str(error)}
