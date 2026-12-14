"""Bounded, local preservation evidence; reuses installed readers, never converts inputs."""
from pathlib import Path
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
import xml.etree.ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parent))
MEDIA_FORMATS = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,wav,mp3,ogg,flac,aac,aiff,caf,mpeg,mpegts,asf,flv,ape,au,ac3,eac3'


def input_options(container=''):
    options = ['-protocol_whitelist', 'file,pipe', '-format_whitelist', MEDIA_FORMATS]
    if 'mov' in str(container).split(','):
        options += ['-enable_drefs', '0', '-use_absolute_path', '0']
    return options


def fingerprint(path, max_bytes=32 * 1024**3, max_seconds=300):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Preservation evidence requires a regular file, not a link or folder.')
    if path.stat().st_size > max_bytes:
        raise ValueError('The file exceeds the preservation fingerprint size limit.')
    digest, size, started = hashlib.sha256(), 0, time.monotonic()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            size += len(block)
            if size > max_bytes or time.monotonic() - started > max_seconds:
                raise ValueError('The file exceeded the preservation fingerprint size or time limit.')
            digest.update(block)
    return {'sha256': digest.hexdigest(), 'bytes': size}


def bounded_output(args, limit=2 * 1024 * 1024):
    process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    timer = threading.Timer(60, process.kill); timer.daemon = True; timer.start()
    try:
        output = process.stdout.read(limit + 1)
        if len(output) > limit:
            raise ValueError('The installed reader exceeded the evidence size limit.')
        if process.wait():
            raise ValueError('The installed reader could not inspect this file.')
        return output
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill(); process.wait()
        process.stdout.close()


def media(path):
    reader = shutil.which('ffprobe')
    if not reader:
        raise ValueError('The installed ffprobe reader is unavailable.')
    fields = 'stream=codec_type,codec_name,width,height,pix_fmt,sample_rate,channels,nb_frames,avg_frame_rate,color_primaries,color_transfer,color_space,bits_per_raw_sample:format=duration'
    options = input_options('mov')
    # Single-file image readers and CAF add no playlist or external-file route.
    options[options.index('-format_whitelist') + 1] += ',caf,bmp_pipe,jpeg_pipe,png_pipe,tiff_pipe,webp_pipe,gif'
    return json.loads(bounded_output([reader, '-v', 'error'] + options + ['-show_entries', fields, '-of', 'json', str(path)]))


def document_text(path):
    ending = path.suffix.lower()
    if ending in ('.txt', '.md', '.markdown'):
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('Text exceeds the bounded document comparison size.')
        text = path.read_text(encoding='utf-8-sig')
    elif ending == '.docx':
        with zipfile.ZipFile(path) as package:
            part = package.getinfo('word/document.xml')
            if part.file_size > 8 * 1024 * 1024:
                raise ValueError('Document text exceeds the comparison size.')
            root = ET.fromstring(package.read(part))
        text = ' '.join(element.text or '' for element in root.iter() if element.tag.endswith('}t'))
    elif ending == '.pdf':
        reader = shutil.which('pdftotext')
        if not reader or path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError('The installed PDF text reader is unavailable or this file exceeds its comparison bound.')
        text = bounded_output([reader, '-enc', 'UTF-8', str(path), '-']).decode('utf-8')
    elif ending in ('.rtf', '.html', '.htm', '.doc', '.odt') and Path('/usr/bin/textutil').is_file():
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('Document exceeds the comparison size.')
        text = bounded_output(['/usr/bin/textutil', '-convert', 'txt', '-stdout', str(path)]).decode('utf-8')
    else:
        raise ValueError('No bounded text reader is supported for this document format.')
    normalized = ' '.join(text.split())
    if not normalized:
        raise ValueError('No nonempty text was extracted; text preservation was not established.')
    return {'sha256': hashlib.sha256(normalized.encode('utf-8')).hexdigest(), 'characters': len(normalized)}


def compare_value(before, after, evidence):
    if before is None or after is None or before in ('unknown', 'N/A', '0/0') or after in ('unknown', 'N/A', '0/0'):
        result = 'not_verified'
    else:
        result = 'kept' if before == after else 'changed'
    return {'source': before, 'output': after, 'result': result, 'evidence': evidence}


def inspect(source, output, operation):
    source, output = Path(source), Path(output)
    if source.resolve() == output.resolve():
        raise ValueError('A preservation comparison requires a separate converted copy.')
    source_file, output_file = fingerprint(source), fingerprint(output)
    properties = {'file_bytes': compare_value(source_file, output_file, 'SHA256 and byte count of both measured files')}
    unchecked = ['source_state_before_conversion', 'all_metadata', 'perceptual_quality', 'project_dependencies']
    expected = []
    kind = source.suffix.lower()
    media_endings = {'.wav','.aif','.aiff','.flac','.mp3','.m4a','.aac','.ogg','.opus','.caf','.wma',
                     '.png','.jpg','.jpeg','.heic','.heif','.tiff','.tif','.bmp','.gif','.webp',
                     '.mp4','.mov','.m4v','.mkv','.avi','.webm','.mpg','.mpeg'}
    if kind in media_endings:
        unchecked.extend(['decoded_samples_or_pixels', 'complete_playback', 'transparency', 'display_orientation'])
        try:
            before, after = media(source), media(output)
            old, new = before.get('streams', []), after.get('streams', [])
            properties['stream_types'] = compare_value([s.get('codec_type') for s in old], [s.get('codec_type') for s in new], 'Independent installed ffprobe readback')
            for index in range(max(len(old), len(new))):
                left = old[index] if index < len(old) else {}
                right = new[index] if index < len(new) else {}
                for field in sorted(set(left) | set(right)):
                    properties['stream_%d.%s' % (index, field)] = compare_value(left.get(field), right.get(field), 'Installed ffprobe field; matching fields do not prove sample/pixel identity')
            properties['duration_seconds'] = compare_value(before.get('format', {}).get('duration'), after.get('format', {}).get('duration'), 'Reported container duration; no playback check')
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            unchecked.append('media_structure: ' + str(error))
        if output.suffix.lower() in ('.jpg', '.jpeg'):
            expected.append('JPEG uses lossy encoding and does not retain an alpha transparency channel.')
        if output.suffix.lower() in ('.mp3', '.m4a', '.aac', '.gif') or operation in ('Compress', 'Trim silence', 'Remove background'):
            expected.append('This operation can change samples, pixels, timing or selected content; perceptual fidelity is not claimed.')
    else:
        unchecked.extend(['layout', 'fonts', 'embedded_media', 'links', 'comments_and_annotations'])
        try:
            before, after = document_text(source), document_text(output)
            properties['normalized_document_text'] = compare_value(before, after, 'Extracted text normalized only by collapsing whitespace; layout and reading order are not established')
        except (ValueError, OSError, UnicodeError, zipfile.BadZipFile, KeyError, ET.ParseError, subprocess.SubprocessError) as error:
            unchecked.append('document_text: ' + str(error))
    if fingerprint(source) != source_file or fingerprint(output) != output_file:
        raise ValueError('An input changed while its preservation evidence was being read.')
    return {'version': 1, 'scope': 'Bounded file structure and optional extracted text comparison; no universal fidelity claim',
            'operation': operation, 'source_file': source_file, 'output_file': output_file,
            'properties': properties, 'expected_changes': expected, 'not_verified': unchecked}


def save_report(output, contract, report_directory=None):
    output = Path(output)
    directory = Path(report_directory) if report_directory else output.parent
    document = {'preservation': contract, 'output_file': contract['output_file']}
    with tempfile.TemporaryDirectory(prefix='.preservation-', dir=directory) as scratch:
        staged = Path(scratch) / 'report.json'
        with staged.open('w', encoding='utf-8') as stream:
            size = 0
            for part in json.JSONEncoder(ensure_ascii=True, indent=2).iterencode(document):
                size += len(part)
                if size > 16 * 1024 * 1024:
                    raise ValueError('The preservation report exceeds its supported size bound.')
                stream.write(part)
        for index in range(1, 100000):
            report = directory / (output.name + ('' if index == 1 else ' ' + str(index)) + '.preservation.json')
            try:
                os.link(staged, report)
                return report
            except FileExistsError:
                continue
    raise ValueError('No unused preservation report name was available.')


def summary(contract):
    counts = {kind: sum(item.get('result') == kind for item in contract['properties'].values()) for kind in ('kept', 'changed', 'not_verified')}
    return 'Preservation check: %d kept, %d changed; %d properties unchecked. Details are saved beside the copy.' % (counts['kept'], counts['changed'], counts['not_verified'] + len(contract['not_verified']))


def readback(report, output):
    report = Path(report)
    if report.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('The preservation report exceeds the readback limit.')
    document = json.loads(report.read_text())
    contract = document.get('preservation', {})
    if not isinstance(contract, dict) or contract.get('version') != 1 or not isinstance(document.get('output_file'), dict):
        raise ValueError('This report has no supported output binding.')
    expected = document['output_file']
    if expected.get('kind') == 'tree':
        spec = importlib.util.spec_from_file_location('flower_archive_readback', Path(__file__).with_name('convert_flower_extract_and_repack_archives.py'))
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        measured = {'kind': 'tree', 'manifest': module.tree_manifest(Path(output))}
    else:
        measured = fingerprint(output)
    if measured != expected:
        raise ValueError('The copy no longer matches the preservation report.')
    return {'status': 'matches_reported_output_bytes' if expected.get('kind') != 'tree' else 'matches_reported_output_tree', 'preservation': contract,
            'scope': 'Report authenticity and unmeasured properties remain unverified.'}


def main():
    try:
        args = json.loads(sys.argv[1])
        if args.get('action') == 'readback':
            result = readback(args['report'], args['output'])
        else:
            contract = inspect(args['source'], args['output'], args.get('operation', 'Conversion'))
            report = save_report(args['output'], contract, args.get('report_directory'))
            result = {'report': str(report), 'summary': summary(contract), 'preservation': contract}
    except Exception as error:
        result = {'problem': str(error)}
    print(json.dumps(result, ensure_ascii=True))
