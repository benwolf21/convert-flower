"""Photos makes resized, compared or text-watermarked PNG copies using the existing image engine."""
import json
import io
import hashlib
import math
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import zlib

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps
from . import video as copies

NAME = 'image_formats'
MAX_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_SIDE = 32_768
MAX_SCANLINES = 128 * 1024 * 1024


def number(value, label, low, high, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(label + ' must be a finite number.')
    if not low <= value <= high or not math.isfinite(value) or (integer and int(value) != value):
        raise ValueError(label + ' is outside its supported range.')
    return int(value) if integer else float(value)


def source_file(value):
    if not isinstance(value, str) or not value.strip(): raise ValueError('Choose an image file.')
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file() or path.stat().st_size > MAX_BYTES: raise ValueError('Choose an image file no larger than 64 MiB.')
    return path


def upright(path):
    with Image.open(path) as raw:
        if raw.width * raw.height > MAX_PIXELS or max(raw.size) > MAX_SIDE:
            raise ValueError('This image exceeds the 20 million pixel or 32768-pixel side limit.')
        if getattr(raw, 'n_frames', 1) != 1: raise ValueError('Animations and multiple-page images are not supported here.')
        if raw.mode not in ('RGB', 'RGBA', 'P', 'L', 'LA', '1'):
            raise ValueError('This operation supports 8-bit RGB, grayscale or palette images. High-depth and CMYK images are refused.')
        profile = raw.info.get('icc_profile')
        if profile and raw.mode not in ('RGB', 'RGBA', 'P'):
            raise ValueError('A grayscale color profile needs color-managed conversion before this operation.')
        raw.load()
        image = ImageOps.exif_transpose(raw).convert('RGBA')
        image.info.clear()
        return image, profile


def resized(image, args):
    has_width, has_percent = args.get('width') is not None, args.get('percent') is not None
    if has_width == has_percent: raise ValueError('Choose exactly one of width or percent.')
    if has_width:
        width = number(args['width'], 'Width', 1, MAX_SIDE, integer=True)
        height = max(1, round(image.height * width / image.width))
    else:
        scale = number(args['percent'], 'Percent', 0.001, 10000) / 100
        width, height = max(1, round(image.width * scale)), max(1, round(image.height * scale))
    if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        raise ValueError('The result exceeds the 20 million pixel or 32768-pixel side limit.')
    return image.resize((width, height), Image.Resampling.LANCZOS)


def compared(image, other):
    if image.size != other.size: raise ValueError('Comparison requires equal upright dimensions. Resize a copy explicitly first.')
    difference = ImageChops.difference(image, other)
    channels = difference.split()
    maximum = channels[0]
    for channel in channels[1:]: maximum = ImageChops.lighter(maximum, channel)
    histogram = maximum.histogram()
    pixels = image.width * image.height
    changed = pixels - histogram[0]
    details = {'width':image.width,'height':image.height,'pixels':pixels,'different_pixels':changed,
               'different_percent':100 * changed / pixels,
               'mean_max_channel_delta':sum(i * count for i, count in enumerate(histogram)) / pixels,
               'rms_max_channel_delta':math.sqrt(sum(i * i * count for i, count in enumerate(histogram)) / pixels),
               'maximum_channel_delta':max(i for i, count in enumerate(histogram) if count),
               'pixel_numbers_equal':changed == 0}
    return maximum, details


def annotated(image, args):
    shapes = args.get('shapes')
    if not isinstance(shapes, list) or not 1 <= len(shapes) <= 50:
        raise ValueError('Give 1 to 50 shapes: box, arrow or text.')
    color = args.get('color', [255, 59, 48])
    if not (isinstance(color, list) and len(color) == 3 and all(type(c) is int and 0 <= c <= 255 for c in color)):
        raise ValueError('Colour is three whole numbers from 0 to 255.')
    line = number(args.get('line_width', 4), 'Line width', 1, 40, integer=True)
    layer = Image.new('RGBA', image.size)
    draw = ImageDraw.Draw(layer)
    fill = (*color, 255)

    def point(value):
        if not (isinstance(value, list) and len(value) == 2 and all(type(v) in (int, float) for v in value)):
            raise ValueError('A point is [x, y].')
        x, y = value
        if not (0 <= x < image.width and 0 <= y < image.height):
            raise ValueError('A point lies outside the picture.')
        return x, y
    for shape in shapes:
        kind = shape.get('kind') if isinstance(shape, dict) else None
        if kind == 'box':
            box = shape.get('box')
            if not (isinstance(box, list) and len(box) == 4):
                raise ValueError('A box is [left, top, right, bottom].')
            (x0, y0), (x1, y1) = point(box[:2]), point(box[2:])
            draw.rectangle([min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)], outline=fill, width=line)
        elif kind == 'arrow':
            (x0, y0), (x1, y1) = point(shape.get('from')), point(shape.get('to'))
            length = math.hypot(x1 - x0, y1 - y0)
            if length < 1:
                raise ValueError('An arrow needs two different points.')
            draw.line([x0, y0, x1, y1], fill=fill, width=line)
            head, angle = max(10, line * 4), math.atan2(y1 - y0, x1 - x0)
            draw.polygon([(x1, y1), (x1 - head * math.cos(angle - 0.45), y1 - head * math.sin(angle - 0.45)),
                          (x1 - head * math.cos(angle + 0.45), y1 - head * math.sin(angle + 0.45))], fill=fill)
        elif kind == 'text':
            text = shape.get('text')
            if not isinstance(text, str) or not text.strip() or len(text) > 300 or any(ord(c) < 32 for c in text):
                raise ValueError('Use one line of text, from 1 to 300 characters.')
            size = number(shape.get('font_size', 28), 'Font size', 8, 300, integer=True)
            font_path = Path('/System/Library/Fonts/Supplemental/Arial.ttf')
            font = ImageFont.truetype(str(font_path), size) if font_path.is_file() else ImageFont.load_default(size=size)
            draw.text(point(shape.get('at')), text, font=font, fill=fill)
        else:
            raise ValueError('Each shape is a box, an arrow or text.')
    return Image.alpha_composite(image, layer), {'shapes': len(shapes), 'color': color, 'line_width': line}


def marked(image, args):
    text = args.get('text')
    if not isinstance(text, str) or not text.strip() or len(text) > 300 or any(ord(c) < 32 for c in text):
        raise ValueError('Use one line of watermark text, from 1 to 300 characters.')
    size = number(args.get('font_size', 24), 'Font size', 8, 300, integer=True)
    opacity = number(args.get('opacity', 0.65), 'Opacity', 0.001, 1)
    position = args.get('position', 'bottom_right')
    if position not in ('top_left','top_right','bottom_left','bottom_right','center'):
        raise ValueError('Choose a supported watermark position.')
    font_path = Path('/System/Library/Fonts/Supplemental/Arial.ttf')
    font = ImageFont.truetype(str(font_path), size) if font_path.is_file() else ImageFont.load_default(size=size)
    overlay = Image.new('RGBA', image.size)
    draw = ImageDraw.Draw(overlay)
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    width, height = right - left, bottom - top
    margin = max(1, min(16, min(image.size) // 20))
    if width <= 0 or height <= 0 or width + margin * 2 > image.width or height + margin * 2 > image.height:
        raise ValueError('This watermark does not fit. Reduce its font size or text length.')
    x = margin if position.endswith('left') else image.width - margin - width
    y = margin if position.startswith('top') else image.height - margin - height
    if position == 'center': x, y = (image.width - width) // 2, (image.height - height) // 2
    draw.text((x - left, y - top), text, font=font, fill=(255,255,255,round(255 * opacity)))
    return Image.alpha_composite(image, overlay), {'text':text,'position':position,'font_size':size,'opacity':opacity,
                                                   'bounds':[x,y,x + width,y + height]}


def png_chunks(data):
    if data[:8] != b'\x89PNG\r\n\x1a\n': raise ValueError('Choose a PNG file for lossless optimization.')
    chunks = []; position = 8; ended = False; saw_data = False; closed_data = False
    while position < len(data):
        if len(chunks) >= 100000 or position + 12 > len(data): raise ValueError('Invalid or excessive PNG chunks.')
        size = struct.unpack('>I', data[position:position + 4])[0]
        stop = position + size + 12
        if stop > len(data): raise ValueError('Truncated PNG chunk.')
        kind = data[position + 4:position + 8]; payload = data[position + 8:stop - 4]
        crc = struct.unpack('>I', data[stop - 4:stop])[0]
        if zlib.crc32(kind + payload) & 0xffffffff != crc: raise ValueError('PNG chunk checksum failed.')
        if kind in (b'acTL',b'fcTL',b'fdAT'): raise ValueError('Animated PNG optimization is not supported.')
        if kind == b'dSIG': raise ValueError('Digitally signed PNG files are not recompressed.')
        if not chunks and (kind != b'IHDR' or size != 13): raise ValueError('PNG must begin with one valid image header.')
        if chunks and kind == b'IHDR': raise ValueError('Duplicate PNG image header.')
        if kind[:1].isupper() and kind not in (b'IHDR',b'PLTE',b'IDAT',b'IEND'): raise ValueError('Unknown critical PNG chunk.')
        if kind == b'IDAT':
            if closed_data: raise ValueError('PNG image-data chunks must be consecutive.')
            saw_data = True
        elif saw_data: closed_data = True
        chunks.append((kind,payload,data[position:stop])); position = stop
        if kind == b'IEND':
            if size or not saw_data or position != len(data): raise ValueError('Invalid PNG end or trailing data.')
            ended = True; break
    if not ended: raise ValueError('Incomplete PNG.')
    return chunks


def inflated(data):
    decoder = zlib.decompressobj()
    raw = decoder.decompress(data, MAX_SCANLINES + 1)
    if len(raw) > MAX_SCANLINES or decoder.unconsumed_tail: raise ValueError('PNG expanded data exceeds 128 MiB.')
    if not decoder.eof or decoder.unused_data: raise ValueError('Invalid or incomplete PNG compressed data.')
    return raw


def optimize_png(source):
    with source.open('rb') as stream: original = stream.read(MAX_BYTES + 1)
    if len(original) > MAX_BYTES: raise ValueError('Choose an image file no larger than 64 MiB.')
    chunks = png_chunks(original)
    with Image.open(io.BytesIO(original)) as image:
        if image.width * image.height > MAX_PIXELS or max(image.size) > MAX_SIDE: raise ValueError('PNG dimensions exceed the image limits.')
        image.load()
    raw = inflated(b''.join(payload for kind,payload,_ in chunks if kind == b'IDAT'))
    compressed = zlib.compress(raw, 9)
    if inflated(compressed) != raw: raise ValueError('PNG scanline verification failed.')
    output = [original[:8]]; added = False
    for kind, payload, chunk in chunks:
        if kind == b'IDAT':
            if not added:
                body = b'IDAT' + compressed
                output.append(struct.pack('>I',len(compressed)) + body + struct.pack('>I',zlib.crc32(body) & 0xffffffff))
                added = True
        else: output.append(chunk)
    candidate = b''.join(output)
    details = {'original_bytes':len(original),'candidate_bytes':len(candidate),'saved_bytes':max(0,len(original)-len(candidate)),
               'scanlines_unchanged':True,'metadata_chunks_unchanged':True}
    if len(candidate) >= len(original):
        return {'status':'completed','output':None,'outputs':[],'details':details,
                'summary':'This PNG did not become smaller. No new file was created; original unchanged.'}
    with tempfile.TemporaryDirectory(prefix='.convert-image-', dir=source.parent) as folder:
        staged = Path(folder) / 'copy.png'; staged.write_bytes(candidate)
        output_path = copies.publish(staged, source, 'optimized', '.png')
    return {'status':'completed','output':output_path,'outputs':[output_path],'details':details,
            'summary':'Saved %d bytes in a new PNG copy. Pixel scanlines and all other chunks, including metadata, are unchanged.' % details['saved_bytes']}


SHARPNESS_ENDINGS = {'.jpg','.jpeg','.png','.webp','.tif','.tiff','.bmp'}


def sharpness_score(path):
    import numpy as np
    with Image.open(path) as raw:
        gray = raw.convert('L')
        gray.thumbnail((1024, 1024))
        grid = np.asarray(gray, dtype=float)
    if min(grid.shape) < 3: raise ValueError('Too small to judge.')
    laplace = grid[:-2, 1:-1] + grid[2:, 1:-1] + grid[1:-1, :-2] + grid[1:-1, 2:] - 4 * grid[1:-1, 1:-1]
    return float(laplace.var())


def sharpness(args):
    target = Path(str(args.get('path') or '')).expanduser().resolve(strict=True)
    files = [target] if target.is_file() else sorted(p for p in target.iterdir() if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in SHARPNESS_ENDINGS)
    if not files: raise ValueError('That folder has no pictures this can read.')
    if len(files) > 200: raise ValueError('At most 200 pictures at a time.')
    rows, skipped = [], []
    for path in files:
        try: rows.append({'file': path.name, 'sharpness': round(sharpness_score(path), 2)})
        except (ValueError, OSError, Image.DecompressionBombError) as error: skipped.append({'file': path.name, 'why': str(error)[:80]})
    if not rows: raise ValueError('None of those pictures could be read.')
    rows.sort(key=lambda r: -r['sharpness'])
    for rank, row in enumerate(rows, 1): row['rank'] = rank
    return {'status':'completed','pictures':rows,'skipped':skipped,'sharpest':rows[0]['file'],'softest':rows[-1]['file'],
            'summary':'Scored %d picture(s) by edge detail (variance of the Laplacian on a 1024 pixel copy); higher is sharper. Compare pictures of the same scene or size: a plain sky scores low even when it is in focus. Nothing was changed.' % len(rows)}


def picture_fingerprint(path):
    with Image.open(path) as raw:
        gray = raw.convert('L').resize((9, 8), Image.LANCZOS)
        pixels = list(gray.getdata())
    bits = 0
    for row in range(8):
        for column in range(8):
            bits = (bits << 1) | (pixels[row * 9 + column] > pixels[row * 9 + column + 1])
    return bits


def find_duplicates(args):
    import hashlib
    target = Path(str(args.get('path') or '')).expanduser().resolve(strict=True)
    if not target.is_dir(): raise ValueError('Give a folder of pictures.')
    distance = args.get('distance', 5)
    if isinstance(distance, bool) or not isinstance(distance, int) or not 0 <= distance <= 20: raise ValueError('Distance is a whole number from 0 to 20.')
    files = sorted(p for p in target.iterdir() if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in SHARPNESS_ENDINGS)
    if not files: raise ValueError('That folder has no pictures this can read.')
    if len(files) > 500: raise ValueError('At most 500 pictures at a time.')
    exact, prints, skipped = {}, [], []
    for path in files:
        exact.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(), []).append(path.name)
        try: prints.append((path.name, picture_fingerprint(path)))
        except (ValueError, OSError, Image.DecompressionBombError) as error: skipped.append({'file': path.name, 'why': str(error)[:80]})
    same = [names for names in exact.values() if len(names) > 1]
    pairs = []
    for a in range(len(prints)):
        for b in range(a + 1, len(prints)):
            apart = bin(prints[a][1] ^ prints[b][1]).count('1')
            if apart <= distance and not any(prints[a][0] in names and prints[b][0] in names for names in same):
                pairs.append({'files': [prints[a][0], prints[b][0]], 'bits_apart': apart})
    pairs.sort(key=lambda row: row['bits_apart'])
    return {'status':'completed','exact_copies':same,'look_alikes':pairs,'skipped':skipped,'pictures_checked':len(files),
            'summary':'Checked %d picture(s): %d group(s) are byte-for-byte copies, %d pair(s) look alike (a 64 bit fingerprint of the picture, at most %d bits apart). Nothing was moved or deleted.' % (len(files), len(same), len(pairs), distance)}


CONVERT_FROM = {'.heic','.heif','.png','.jpg','.jpeg','.tif','.tiff','.bmp','.gif'}
CONVERT_TO = {'jpeg': ('.jpg', 'jpeg'), 'jpg': ('.jpg', 'jpeg'), 'png': ('.png', 'png'), 'tiff': ('.tiff', 'tiff'), 'heic': ('.heic', 'heic')}


def convert_format(args):
    target = Path(str(args.get('path') or '')).expanduser().resolve(strict=True)
    to = str(args.get('to') or 'jpeg').lower()
    if to not in CONVERT_TO: raise ValueError('Convert to jpeg, png, tiff or heic.')
    suffix, name = CONVERT_TO[to]
    quality = args.get('quality')
    if quality is not None and (isinstance(quality, bool) or not isinstance(quality, int) or not 1 <= quality <= 100): raise ValueError('Quality is a whole number from 1 to 100.')
    files = [target] if target.is_file() else sorted(p for p in target.iterdir() if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in CONVERT_FROM)
    if not files: raise ValueError('That folder has no pictures this can convert.')
    if len(files) > 200: raise ValueError('At most 200 pictures at a time.')
    done, skipped = [], []
    for source in files:
        if source.suffix.lower() not in CONVERT_FROM or source.stat().st_size > MAX_BYTES:
            skipped.append({'file': source.name, 'why': 'not a picture type this converts, or over 64 MiB'}); continue
        if source.suffix.lower() in ('.jpg', '.jpeg') and name == 'jpeg' or source.suffix.lower() == '.png' and name == 'png':
            skipped.append({'file': source.name, 'why': 'already that format'}); continue
        with tempfile.TemporaryDirectory(prefix='.convert-format-', dir=source.parent) as folder:
            staged = Path(folder) / ('copy' + suffix)
            command = ['/usr/bin/sips', '-s', 'format', name] + (['-s', 'formatOptions', str(quality)] if quality and name in ('jpeg', 'heic') else []) + [str(source), '--out', str(staged)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=120)
            if result.returncode or not staged.is_file() or staged.stat().st_size == 0:
                skipped.append({'file': source.name, 'why': (result.stderr or result.stdout).strip().splitlines()[-1][:120] if (result.stderr or result.stdout).strip() else 'the converter made no file'}); continue
            done.append(copies.publish(staged, source, 'as ' + name, suffix))
    if not done: raise ValueError('Nothing was converted: ' + '; '.join('%s (%s)' % (s['file'], s['why']) for s in skipped[:3]))
    return {'status': 'completed', 'outputs': done, 'output': done[0], 'converted': len(done), 'skipped': skipped,
            'summary': 'Converted %d picture(s) to %s as new copies beside the originals; originals unchanged. The camera data (date, place, orientation) is kept.' % (len(done), name.upper())}


def run(args):
    try:
        if not isinstance(args, dict): raise ValueError('Supply an image action and file as an object.')
        if args.get('action') == 'sharpness': return sharpness(args)
        if args.get('action') == 'find_duplicates': return find_duplicates(args)
        if args.get('action') == 'convert_format': return convert_format(args)
        source = source_file(args.get('path'))
        if args.get('action') == 'optimize_png': return optimize_png(source)
        image, profile = upright(source)
        action = args.get('action')
        details = {'upright_width':image.width,'upright_height':image.height}
        if action == 'resize':
            output = resized(image, args); label = 'resized'
            details.update(width=output.width,height=output.height)
            note = '%d × %d pixels.' % output.size
        elif action == 'compare':
            other, other_profile = upright(source_file(args.get('other')))
            output, difference = compared(image, other); label = 'difference'
            details.update(difference); details['color_profiles_equal'] = profile == other_profile
            profile = None
            note = '%d differing pixels (%.4f%%). Numeric RGBA comparison; color profile equality: %s.' % (details['different_pixels'],details['different_percent'],details['color_profiles_equal'])
        elif action == 'watermark':
            output, mark = marked(image, args); label = 'watermarked'; details.update(mark)
            note = 'Text watermark added.'
        elif action == 'annotate':
            output, drawn = annotated(image, args); label = 'annotated'; details.update(drawn)
            note = '%d shapes drawn.' % drawn['shapes']
        else: raise ValueError('Choose resize, compare, watermark, annotate or optimize_png.')
        with tempfile.TemporaryDirectory(prefix='.convert-image-', dir=source.parent) as folder:
            staged = Path(folder) / 'copy.png'
            output.save(staged, format='PNG', icc_profile=profile)
            output_path = copies.publish(staged, source, label, '.png')
        return {'status':'completed','output':output_path,'outputs':[output_path],'details':details,
                'summary':note + ' New PNG copy saved; original unchanged. Camera orientation is baked into pixels; old EXIF was not copied.'}
    except (ValueError, TypeError, OSError, KeyError, zlib.error, subprocess.SubprocessError, Image.DecompressionBombError) as error:
        return {'status':'problem','problem':str(error)}
