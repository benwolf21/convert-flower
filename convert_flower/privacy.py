"""Convert Flower reads embedded tags and writes checked metadata-cleaned sibling copies."""
from contextlib import ExitStack
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import zlib

from . import video

NAME = 'file_metadata'
IMAGE_ENDINGS = {'.jpg','.jpeg','.png','.webp','.tif','.tiff','.gif','.heic','.heif','.bmp'}
MEDIA_ENDINGS = {'.mp3','.wav','.aif','.aiff','.flac','.m4a','.aac','.ogg','.opus','.caf','.mp4','.mov','.mkv','.webm','.avi'}
MAX_IMAGE_BYTES = 256 * 1024 * 1024
MEDIAINFO_RUNTIME = Path.home() / '.convert-flower/mediainfo'
MEDIAINFO_FILES = {
    'bin/mediainfo':'d3719025d2068daf5629ac08b168243ce9fb61a3a1ea8e2b4c47265dd111bfb8',
    'lib/libmediainfo.0.dylib':'2c134850ad0102d747727b20930f0793f7cd2a51b7a3bcc904d55219f90c064c',
    'lib/libzen.0.dylib':'728b4c382ca588531bbf657127ce3848635bdb467c02856dc039fa7532d3f900',
}
PNG_KEEP = {b'IHDR',b'PLTE',b'IDAT',b'IEND',b'tRNS',b'gAMA',b'cHRM',b'sRGB',b'iCCP',b'sBIT',b'bKGD',b'pHYs',b'acTL',b'fcTL',b'fdAT'}


def plain(value, depth=0):
    if depth > 8:
        return '(nested metadata)'
    if isinstance(value, dict):
        return {str(k):plain(v,depth+1) for k,v in list(value.items())[:200]}
    if isinstance(value, (list,tuple)):
        return [plain(v,depth+1) for v in value[:200]]
    if isinstance(value, bytes):
        return value[:200].decode('utf-8','replace')
    if isinstance(value, (str,int,bool)) or value is None:
        return value[:1000] if isinstance(value,str) else value
    try:
        number=float(value)
        if math.isfinite(number):return number
    except (TypeError,ValueError,ZeroDivisionError):
        pass
    return str(value)[:1000]


def image_info(path):
    from PIL import Image, ExifTags
    with Image.open(path) as image:
        exif=image.getexif()
        tags={ExifTags.TAGS.get(k,str(k)):plain(v) for k,v in exif.items()}
        for tag,label in ((34853,'GPSInfo'),(34665,'ExifIFD')):
            if tag in exif:
                values=exif.get_ifd(tag)
                names=ExifTags.GPSTAGS if tag==34853 else ExifTags.TAGS
                tags[label]={names.get(k,str(k)):plain(v) for k,v in values.items()}
        return {'kind':'image','format':image.format,'width':image.width,'height':image.height,'mode':image.mode,
                'frames':getattr(image,'n_frames',1),'orientation':int(exif.get(274,1)),
                'tags':tags,'other_metadata':{k:plain(v) for k,v in image.info.items() if k not in ('exif','icc_profile')},
                'color_profile_bytes':len(image.info.get('icc_profile') or b'')}


def exif_orientation(value):
    # A minimal TIFF with only the display-orientation tag.
    return b'MM\x00*\x00\x00\x00\x08\x00\x01\x01\x12\x00\x03\x00\x00\x00\x01'+struct.pack('>H',value)+b'\x00\x00\x00\x00\x00\x00'


def jpeg_clean(data,orientation=1):
    if not data.startswith(b'\xff\xd8'):
        raise ValueError('Not a JPEG stream.')
    out=[b'\xff\xd8'];scans=[];pos=2;ended=False;count=0
    if orientation!=1:
        payload=b'Exif\x00\x00'+exif_orientation(orientation)
        out.append(b'\xff\xe1'+struct.pack('>H',len(payload)+2)+payload)
    while pos<len(data):
        count+=1
        if count>100000 or data[pos]!=255:
            raise ValueError('Invalid or excessive JPEG markers.')
        start=pos;pos+=1
        while pos<len(data) and data[pos]==255:pos+=1
        if pos>=len(data):raise ValueError('Truncated JPEG marker.')
        marker=data[pos];pos+=1
        if marker==0xd9:
            out.append(data[start:pos]);ended=True;break
        if marker in (0,0xd8) or 0xd0<=marker<=0xd7:
            raise ValueError('Unexpected JPEG marker outside image data.')
        if marker==1:
            out.append(data[start:pos]);continue
        if pos+2>len(data):raise ValueError('Truncated JPEG header.')
        length=struct.unpack('>H',data[pos:pos+2])[0]
        if length<2 or pos+length>len(data):raise ValueError('Invalid JPEG segment length.')
        end=pos+length;payload=data[pos+2:end];full=data[start:end];pos=end
        if marker==0xda:
            out.append(full);scan=pos
            while True:
                ff=data.find(b'\xff',scan)
                if ff<0:raise ValueError('JPEG scan has no closing marker.')
                cursor=ff+1
                while cursor<len(data) and data[cursor]==255:cursor+=1
                if cursor>=len(data):raise ValueError('Truncated JPEG scan.')
                code=data[cursor]
                if code==0 or 0xd0<=code<=0xd7:
                    scan=cursor+1;continue
                scans.append(data[pos:ff]);out.append(data[pos:ff]);pos=ff;break
        elif marker==0xe0 and payload.startswith(b'JFIF\x00'):
            if len(payload)<14:raise ValueError('Truncated JFIF header.')
            payload=payload[:12]+b'\x00\x00'
            out.append(b'\xff\xe0'+struct.pack('>H',len(payload)+2)+payload)
        elif marker==0xe2 and payload.startswith(b'ICC_PROFILE\x00'):
            out.append(full)
        elif marker==0xee and payload.startswith(b'Adobe'):
            out.append(full)
        elif not (0xe0<=marker<=0xef or marker==0xfe):
            out.append(full)
    if not ended or not scans:raise ValueError('Incomplete JPEG image.')
    return b''.join(out),hashlib.sha256(b''.join(scans)).hexdigest()


def png_clean(data,orientation=1):
    signature=b'\x89PNG\r\n\x1a\n'
    if not data.startswith(signature):raise ValueError('Not a PNG stream.')
    out=[signature];compressed=[];pos=8;ended=False;count=0
    while pos<len(data):
        count+=1
        if count>100000 or pos+12>len(data):raise ValueError('Truncated or excessive PNG chunks.')
        size=struct.unpack('>I',data[pos:pos+4])[0];end=pos+12+size
        if end>len(data):raise ValueError('Truncated PNG chunk.')
        kind=data[pos+4:pos+8];payload=data[pos+8:pos+8+size]
        crc=struct.unpack('>I',data[pos+8+size:end])[0]
        if zlib.crc32(kind+payload)&0xffffffff!=crc:raise ValueError('PNG chunk checksum failed.')
        if count==1 and kind!=b'IHDR':raise ValueError('PNG header must come first.')
        if kind in PNG_KEEP:out.append(data[pos:end])
        elif kind[:1].isupper() and kind!=b'eXIf':raise ValueError('Unknown critical PNG chunk.')
        if kind in (b'IDAT',b'fdAT'):compressed.append(payload)
        if kind==b'IHDR' and orientation!=1:
            exif=exif_orientation(orientation);chunk=b'eXIf'+exif
            out.append(struct.pack('>I',len(exif))+chunk+struct.pack('>I',zlib.crc32(chunk)&0xffffffff))
        pos=end
        if kind==b'IEND':ended=True;break
    if not ended or not compressed:raise ValueError('Incomplete PNG image.')
    return b''.join(out),hashlib.sha256(b''.join(compressed)).hexdigest()


def webp_clean(data,orientation=1):
    if len(data)<12 or data[:4]!=b'RIFF' or data[8:12]!=b'WEBP':raise ValueError('Not a WebP stream.')
    stop=struct.unpack('<I',data[4:8])[0]+8
    if stop>len(data):raise ValueError('Truncated WebP container.')
    chunks=[];compressed=[];pos=12;extended=False;count=0
    def chunk(kind,payload):
        return kind+struct.pack('<I',len(payload))+payload+(b'\x00' if len(payload)%2 else b'')
    while pos<stop:
        count+=1
        if count>100000 or pos+8>stop:raise ValueError('Invalid WebP chunk header.')
        kind=data[pos:pos+4];size=struct.unpack('<I',data[pos+4:pos+8])[0];end=pos+8+size+(size%2)
        if end>stop:raise ValueError('Truncated WebP chunk.')
        payload=data[pos+8:pos+8+size]
        if kind==b'VP8X':
            if len(payload)!=10:raise ValueError('Invalid extended WebP header.')
            extended=True;payload=bytes([(payload[0]&~0x0c)|(0x08 if orientation!=1 else 0)])+payload[1:]
        if kind in (b'VP8X',b'VP8 ',b'VP8L',b'ALPH',b'ANIM',b'ANMF',b'ICCP'):
            chunks.append(chunk(kind,payload))
        if kind in (b'VP8 ',b'VP8L',b'ALPH',b'ANMF'):compressed.append(payload)
        pos=end
    if not compressed:raise ValueError('WebP contains no image data.')
    if orientation!=1:
        if not extended:raise ValueError('Oriented WebP needs an extended header.')
        chunks.append(chunk(b'EXIF',b'Exif\x00\x00'+exif_orientation(orientation)))
    payload=b'WEBP'+b''.join(chunks)
    return b'RIFF'+struct.pack('<I',len(payload))+payload,hashlib.sha256(b''.join(compressed)).hexdigest()


def media_info(path):
    result=subprocess.run([video.FFPROBE,'-v','warning','-protocol_whitelist','file,pipe','-show_streams','-show_format','-show_chapters','-show_data_hash','sha256','-of','json',str(path)], capture_output=True,text=True,timeout=1800)
    if result.returncode: raise ValueError(result.stderr[-1600:] or 'Media details could not be read.')
    raw=json.loads(result.stdout)
    keys=('index','codec_type','codec_name','codec_tag_string','profile','level','sample_rate','sample_fmt','bits_per_sample','bits_per_raw_sample','channels','channel_layout','width','height','sample_aspect_ratio','display_aspect_ratio','pix_fmt','field_order','r_frame_rate','avg_frame_rate','time_base','start_time','nb_frames','color_range','color_space','color_transfer','color_primaries','duration','bit_rate','extradata_hash','tags','disposition')
    container=raw.get('format',{})
    return {'kind':'media','parser_warnings':re.sub(r'@ 0x[0-9a-f]+','@ 0x0',result.stderr[-4000:]).strip(),
            'integrity_verified':False,'inspection_scope':'Container and reported stream details only; no warning does not prove complete or playable media.',
            'duration_seconds':raw.get('format',{}).get('duration'),
            'container':{k:container[k] for k in ('format_name','format_long_name','start_time','duration','size','bit_rate','nb_streams') if k in container},
            'tags':raw.get('format',{}).get('tags',{}),'streams':[{k:s[k] for k in keys if k in s} for s in raw.get('streams',[])],
            'chapters':raw.get('chapters',[])}


def inspect(path):
    return image_info(path) if path.suffix.lower() in IMAGE_ENDINGS else media_info(path)


def optional_media_checks(path, runtime=None, runner=None):
    """Supplement, never replace, ffprobe's fields with bounded parser observations."""
    from . import identify as identifiers
    runtime = MEDIAINFO_RUNTIME if runtime is None else Path(runtime)
    runner = identifiers.command if runner is None else runner
    unchecked = {'parser':'MediaInfo 26.10','integrity_verified':False,
                 'scope':'Optional parser observations only. No warning does not prove complete or playable media; streamability describes container layout, not successful playback.'}
    if not (runtime / 'runtime.json').is_file():
        return dict(unchecked, status='not_installed', note='The optional checked MediaInfo runtime is unavailable; existing ffprobe metadata is retained. No download was started.')
    try:
        source_before = identifiers.revision(path)
        if source_before[2] > 512 * 1024 * 1024:
            return dict(unchecked, status='skipped_size_limit', note='The optional full-parser check is limited to 512 MiB; existing metadata is retained.')
        receipt_file = runtime / 'runtime.json'
        receipt_before = identifiers.revision(receipt_file)
        if receipt_before[2] > 16384:
            raise ValueError('The optional MediaInfo receipt exceeds its size limit.')
        receipt = json.loads(receipt_file.read_text(encoding='utf-8'))
        if receipt.get('version') != '26.10' or receipt.get('files') != MEDIAINFO_FILES:
            raise ValueError('The optional MediaInfo receipt does not match its checked version.')
        root = runtime.resolve()
        checked = {}
        for relative, digest in MEDIAINFO_FILES.items():
            file = runtime / relative
            if not file.resolve().is_relative_to(root):
                raise ValueError('The optional MediaInfo runtime has an unexpected file location.')
            checked[relative] = identifiers.pinned(str(file), digest, 32 * 1024 * 1024)
        binary = runtime / 'bin/mediainfo'
        if not os.access(binary, os.X_OK) or not Path('/usr/bin/sandbox-exec').is_file():
            raise ValueError('The optional checked MediaInfo executable or network sandbox is unavailable.')
        with tempfile.TemporaryDirectory(prefix='convert-media-info-') as home:
            # MediaInfo's JSON uses the process locale. C locale corrupts UTF-8
            # tags in the compared build, so set it explicitly in a clean env.
            args = ['/usr/bin/sandbox-exec','-p','(version 1)(allow default)(deny network*)',
                    '/usr/bin/env','-i','PATH=/usr/bin:/bin','LC_ALL=en_US.UTF-8','HOME='+home,
                    'DYLD_LIBRARY_PATH='+str(runtime / 'lib'),str(binary),
                    '--Full','--Output=JSON','--ParseSpeed=1',str(path)]
            answer = runner(args)
        if answer['code']:
            raise ValueError('The optional MediaInfo parser could not finish.')
        output = json.loads(answer['out'])
        if output.get('creatingLibrary',{}).get('version') != '26.10':
            raise ValueError('The optional MediaInfo parser returned an unexpected version.')
        media = output.get('media',{})
        tracks = media.get('track')
        if media.get('@ref') != str(path) or not isinstance(tracks,list) or not 0 < len(tracks) <= 200 or not all(isinstance(t,dict) for t in tracks):
            raise ValueError('The optional MediaInfo parser returned incomplete file observations.')
        general = next((t for t in tracks if t.get('@type') == 'General'),{})
        # This CLI also exits successfully for empty/non-media inputs. A zero
        # exit code is never accepted as recognition, much less validity.
        if not general.get('Format'):
            raise ValueError('The optional MediaInfo parser did not recognize a media container.')
        observations = dict(unchecked, status='observed', warnings=[])
        streamable = general.get('IsStreamable')
        if streamable in ('Yes','No'):
            observations['container_layout_streamable'] = streamable == 'Yes'
        for track in tracks:
            extra = track.get('extra')
            if isinstance(extra,dict) and extra.get('IsTruncated') == 'Yes':
                observations['warnings'].append({'kind':'parser_reports_truncation','track_type':str(track.get('@type') or 'Unknown'),
                    'message':'MediaInfo reports that this media structure is shorter than expected. This is a parser warning, not a complete integrity test.',
                    'parser_details':plain(extra.get('ConformanceErrors',[]))})
        if identifiers.revision(path) != source_before or identifiers.revision(receipt_file) != receipt_before:
            raise ValueError('The source or optional MediaInfo installation changed during reading.')
        for relative, before in checked.items():
            if identifiers.revision(runtime / relative) != before:
                raise ValueError('The optional MediaInfo runtime changed during reading.')
        return observations
    except (OSError,ValueError,TypeError,KeyError,AttributeError,subprocess.SubprocessError) as error:
        return dict(unchecked, status='incomplete', problem=str(error)[:1024])


def copied_streams(info):
    # Match the same video, audio, subtitle ordering as the explicit FFmpeg maps.
    return [s for s in info['streams'] if s.get('codec_type') in ('video','audio','subtitle')
            and not s.get('disposition',{}).get('attached_pic')]


def copied_stream_codecs(info):
    return [(s.get('codec_type'),s.get('codec_name')) for s in copied_streams(info)]


def decoder_value(field,value):
    if value is None or str(value).lower() in ('','unknown','n/a','unspecified'):
        return None
    if field in ('level','sample_rate','bits_per_sample','bits_per_raw_sample','channels','width','height'):
        try:value=int(value)
        except (TypeError,ValueError):return None
        return value if value>0 else None
    if field=='sample_aspect_ratio' and value=='0:1':return None
    if field=='extradata_hash':
        value=str(value).lower()
        if not re.fullmatch(r'sha256:[0-9a-f]{64}',value):
            raise ValueError('A codec-header hash could not be verified.')
    return value


def check_decoder_fields(before,after):
    """Protect playback interpretation separately from the encoded packet bytes."""
    sources,outputs=copied_streams(before),copied_streams(after)
    if copied_stream_codecs(before)!=copied_stream_codecs(after):
        raise ValueError('The cleaned copy did not preserve its selected media stream payloads; no copy was published.')
    result=[]
    by_kind={'audio':('sample_rate','sample_fmt','bits_per_sample','bits_per_raw_sample','channels','channel_layout'),
             'video':('width','height','pix_fmt','sample_aspect_ratio','field_order','color_range','color_space','color_transfer','color_primaries')}
    for index,(source,output) in enumerate(zip(sources,outputs)):
        known={};unknown=[]
        for field in ('profile','level','extradata_hash')+by_kind.get(source.get('codec_type'),()):
            expected=decoder_value(field,source.get(field))
            actual=decoder_value(field,output.get(field))
            if expected is None:
                unknown.append(field)
            elif actual!=expected:
                raise ValueError('The cleaned copy changed or lost decoder field %s in copied stream %d; no copy was published.' % (field,index))
            else:known[field]=expected
        result.append({'stream':index,'kind':source.get('codec_type'),'verified_fields':known,'unverified_fields':unknown})
    return {'status':'verified_available_fields','streams':result,
            'scope':'Only fields reported in the source are checked; missing source fields are not inferred. Stream numbers use the original selected stream order.'}


def stream_payloads(path):
    """Hash packet payloads without decoding or buffering the media in Python.

    A stream hash does not cover timestamps, packet boundaries, codec extradata,
    chapters, or container metadata. Those are deliberately not implied equal.
    """
    raw=video.command([video.FFMPEG,'-v','error','-nostdin','-protocol_whitelist','file,pipe','-i',str(path),
                       '-map','0:V?','-map','0:a?','-map','0:s?','-c','copy',
                       '-f','streamhash','-hash','sha256','-'])
    result=[]
    for line in raw.splitlines():
        if not line.strip():continue
        match=re.fullmatch(r'(\d+),([vas]),SHA256=([0-9a-fA-F]{64})',line.strip())
        if match is None or int(match[1])!=len(result):
            raise ValueError('The copied media stream hashes could not be verified (ffmpeg printed %r).' % line.strip()[:120])
        result.append({'stream':int(match[1]),'kind':match[2],'packet_payload_sha256':match[3].lower()})
    if not result:raise ValueError('There are no copied audio, video or subtitle streams to verify.')
    return result


def packet_manifest(path, info, folder, name):
    """Disk-backed packet evidence: bounded memory, exact rational time comparisons."""
    target=Path(folder)/name
    with target.open('w') as output:
        result=subprocess.run([video.FFPROBE,'-v','error','-protocol_whitelist','file,pipe',
            '-show_packets','-show_entries','packet=stream_index,pts,dts,duration,size,flags,data_hash',
            '-show_data_hash','sha256','-of','compact=p=0:nk=0',str(path)],
            stdout=output,stderr=subprocess.PIPE,text=True,timeout=1800)
    if result.returncode or result.stderr.strip():
        raise ValueError('Packet inspection reported damaged or unreadable media; no copy was published.')
    streams=copied_streams(info)
    with ExitStack() as stack:
        outputs={int(s['index']):stack.enter_context((Path(folder)/(name+'.'+str(i))).open('w'))
                 for i,s in enumerate(streams)}
        for row in stack.enter_context(target.open()):
            values=dict(part.split('=',1) for part in row.strip().split('|') if '=' in part)
            index=int(values.pop('stream_index'))
            if index in outputs:
                if not re.fullmatch(r'SHA256:[0-9a-fA-F]{64}',values.get('data_hash','')):
                    raise ValueError('A packet payload hash is unavailable; no copy was published.')
                outputs[index].write(json.dumps(values,sort_keys=True)+'\n')
    return [Path(folder)/(name+'.'+str(i)) for i in range(len(streams))]


def check_packets(source, output, before, after, folder):
    sources=copied_streams(before); outputs=copied_streams(after)
    if copied_stream_codecs(before)!=copied_stream_codecs(after):
        raise ValueError('Copied stream order or codecs changed; no copy was published.')
    left=packet_manifest(source,before,folder,'before-packets')
    right=packet_manifest(output,after,folder,'after-packets')
    counts=[]
    from itertools import zip_longest
    for a,b,first,second in zip(sources,outputs,left,right):
        count=0
        ta=Fraction(a['time_base']); tb=Fraction(b['time_base'])
        # At most one tick of either container for timestamp rescaling.
        tolerance=max(ta,tb)
        with first.open() as f,second.open() as g:
            for x,y in zip_longest(f,g):
                if x is None or y is None: raise ValueError('Packet boundaries changed; no copy was published.')
                x=json.loads(x);y=json.loads(y)
                for key in ('size','flags','data_hash'):
                    if x.get(key)!=y.get(key): raise ValueError('Packet boundaries or payloads changed; no copy was published.')
                for key in ('pts','dts','duration'):
                    u,v=x.get(key),y.get(key)
                    if u in (None,'N/A') or v in (None,'N/A'):
                        if u!=v: raise ValueError('Packet timing availability changed; no copy was published.')
                    elif abs(int(u)*ta-int(v)*tb)>tolerance:
                        raise ValueError('Packet timing changed; no copy was published.')
                count+=1
        counts.append({'packets':count,'maximum_time_rounding_seconds':float(tolerance)})
    return {'status':'verified_with_timebase_rounding','streams':counts,
            'scope':'Per-stream packet order, boundaries, payload hashes, flags and available PTS/DTS/durations. Missing timestamps remain unverified; no global packet interleave claim.'}


def clean(path):
    from . import identify as identifiers
    source_before=identifiers.revision(path)
    before=inspect(path)
    with tempfile.TemporaryDirectory(prefix='.convert-metadata-',dir=path.parent) as folder:
        staged=Path(folder)/('clean'+path.suffix.lower())
        if before['kind']=='image':
            if path.suffix.lower() not in ('.jpg','.jpeg','.png','.webp'):
                raise ValueError('Lossless metadata cleaning currently supports JPEG, PNG and WebP. This image format was left unchanged.')
            if path.stat().st_size>MAX_IMAGE_BYTES:raise ValueError('The image exceeds the 256 MiB cleaning limit.')
            orientation=before['orientation']
            if orientation not in range(1,9):raise ValueError('The image has an invalid display orientation.')
            method=png_clean if path.suffix.lower()=='.png' else webp_clean if path.suffix.lower()=='.webp' else jpeg_clean
            with path.open('rb') as source:data=source.read(MAX_IMAGE_BYTES+1)
            if len(data)>MAX_IMAGE_BYTES:raise ValueError('The image grew beyond its size limit.')
            result,digest=method(data,orientation);staged.write_bytes(result)
            after=image_info(staged)
            if (after['width'],after['height'],after['orientation'])!=(before['width'],before['height'],orientation):
                raise ValueError('The cleaned image did not preserve dimensions or orientation.')
            if set(after['tags'])-{'Orientation'}:raise ValueError('The cleaned image still contains non-display EXIF tags.')
            if method(result,orientation)[1]!=digest:raise ValueError('Compressed image data changed.')
            details={'compressed_image_sha256':digest,'dimensions_and_orientation_preserved':True,
                     'retained':'Compressed image data, rendering/animation controls and embedded color profile; orientation only when needed. Text/EXIF/GPS/XMP/comment metadata and trailing bytes removed.'}
        else:
            expected_payloads=stream_payloads(path)
            maps=[item for stream in copied_streams(before) for item in ('-map','0:'+str(stream['index']))]
            video.command([video.FFMPEG,'-v','error','-nostdin','-n','-copyts','-protocol_whitelist','file,pipe','-i',str(path)] + maps + ['-map_metadata','-1','-map_metadata:s','-1','-map_chapters','-1','-c','copy',str(staged)])
            after=media_info(staged)
            if after['chapters']:raise ValueError('Chapters remained after cleanup.')
            allowed={'encoder','software','major_brand','minor_version','compatible_brands'}
            if {key.lower() for key in after['tags']}-allowed:raise ValueError('Some container metadata remained; no cleaned copy was published.')
            allowed_stream={'language','handler_name','vendor_id','encoder','duration'}
            if any({key.lower() for key in s.get('tags',{})}-allowed_stream for s in after['streams']):raise ValueError('Some stream metadata remained; no cleaned copy was published.')
            decoder_fields=check_decoder_fields(before,after)
            if stream_payloads(staged)!=expected_payloads:
                raise ValueError('The cleaned copy did not preserve its selected media stream payloads; no copy was published.')
            packet_check=check_packets(path,staged,before,after,folder)
            details={'streams_copied_without_reencoding':True,'chapters_removed':len(before['chapters']),
                     'packet_payload_check':{'status':'verified_equal','streams':expected_payloads},
                     'decoder_field_check':decoder_fields,'packet_structure_check':packet_check,
                     'verified_properties':['selected_stream_codecs','compressed_packet_payloads','reported_decoder_fields_and_codec_headers','stream_order','packet_boundaries','available_packet_timing_with_timebase_rounding'],
                     'not_verified':['missing_packet_timestamps','global_packet_interleaving','unreported_decoder_fields_and_codec_headers','perceptual_quality','all_metadata'],
                     'retained':'Selected encoded media packet payloads and the decoder fields listed above. Unreported fields are unverified. Attached pictures, data attachments and chapters are not copied.'}
        if identifiers.revision(path)!=source_before:
            raise ValueError('The source changed during metadata cleaning; no copy was published.')
        output=video.publish(staged,path,'metadata_cleaned',path.suffix)
    return {'status':'completed','output':output,'outputs':[output],'details':details,
            'summary':'Saved metadata-cleaned copy '+Path(output).name+'. '+
                      ('Copied media packet payloads and reported decoder fields verified equal. ' if before['kind']=='media' else '')+
                      'Original unchanged; content and filenames are not anonymized.'}


CONFORMANCE_RUNTIME = Path.home() / '.convert-flower' / 'mediaconch' / 'mediaconch'
CONFORMANCE_TRACKS = {'General', 'Video', 'Audio', 'Text', 'Other', 'Image', 'Menu'}


def policy_xml(rules):
    from xml.sax.saxutils import quoteattr, escape
    if not isinstance(rules, list) or not 1 <= len(rules) <= 40:
        raise ValueError('Give 1 to 40 policy rules, each with track, field and equals.')
    lines = ['<?xml version="1.0"?>', '<policy type="and" name="Convert Flower policy">']
    for rule in rules:
        track, field, equals = rule.get('track'), rule.get('field'), rule.get('equals')
        if track not in CONFORMANCE_TRACKS or not isinstance(field, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,60}', field) or not isinstance(equals, str) or len(equals) > 200:
            raise ValueError('Each policy rule needs a track (General, Video, Audio, Text, Other, Image or Menu), a field name and an exact value.')
        lines.append('  <rule name=%s value=%s tracktype=%s occurrence="*" operator="=">%s</rule>' % (quoteattr('%s %s is %s' % (track, field, equals)), quoteattr(field), quoteattr(track), escape(equals)))
    return '\n'.join(lines + ['</policy>', ''])


def conformance(path, rules=None, runtime=None):
    """MediaConch implementation checks and optional exact-value policy rules, offline, on the original read-only."""
    runtime = CONFORMANCE_RUNTIME if runtime is None else Path(runtime)
    binary = runtime / 'bin' / 'mediaconch'
    note = 'Implementation checks cover only formats MediaConch supports; a pass is not a playback test or a guarantee of long-term preservation quality.'
    if not os.access(binary, os.X_OK) or not Path('/usr/bin/sandbox-exec').is_file():
        return {'status': 'not_installed', 'engine': 'MediaConch', 'note': 'The MediaConch runtime is not set up; nothing was checked.', 'scope': note}
    def report(extra, home):
        command = ['/usr/bin/sandbox-exec', '-p', '(version 1)(allow default)(deny network*)', '/usr/bin/env', '-i', 'PATH=/usr/bin:/bin', 'HOME=' + home,
                   str(binary), '-mc', '-fj'] + extra + [str(path)]
        done = subprocess.run(command, capture_output=True, text=True, timeout=600, cwd=home)
        try:
            return json.loads(done.stdout)['MediaConch']['media'][0]
        except (ValueError, KeyError, IndexError):
            raise ValueError('MediaConch did not return a readable report (exit %d).' % done.returncode)
    with tempfile.TemporaryDirectory(prefix='convert-mediaconch-') as home:
        media = report([], home)
        if rules:
            policy = Path(home) / 'policy.xml'
            policy.write_text(policy_xml(rules), encoding='utf-8')
            media = dict(media, policies=report(['-p', str(policy)], home).get('policies', []))
    checks = [{'name': c.get('name'), 'passed': c.get('pass_count'), 'failed': c.get('fail_count'), 'warnings': c.get('warn_count'), 'checks_run': c.get('checks_run')}
              for c in media.get('implementationChecks', [])]
    run_checks = [c for c in checks if c['checks_run']]
    failed_checks = [c['name'] for c in checks if c['failed']]
    policies = [{'name': p.get('name'), 'outcome': p.get('outcome'), 'failed_rules': [r.get('name') for r in p.get('rules', []) if r.get('outcome') != 'pass']}
                for p in media.get('policies', [])]
    failed_policy = any(p['outcome'] != 'pass' for p in policies)
    if failed_checks or failed_policy:
        status = 'fails'
    elif media.get('policies') and not rules:
        status = 'incomplete'
    elif run_checks or (rules and policies):
        status = 'conforms'
    else:
        status = 'not_checkable'
    said = {'conforms': 'Passes every check MediaConch ran.', 'fails': 'Fails: ' + '; '.join(failed_checks + [r for p in policies for r in p['failed_rules']])[:400],
            'not_checkable': 'MediaConch has no implementation checker for this format, so nothing was proven either way.', 'incomplete': 'Policy report was incomplete.'}[status]
    return {'status': status, 'engine': 'MediaConch 25.04', 'implementation_checks': checks, 'policies': policies, 'answer': said, 'scope': note, 'original_unchanged': True}


def taken_at(path):
    import datetime
    if path.suffix.lower() in IMAGE_ENDINGS:
        try:
            from PIL import Image
            with Image.open(path) as image:
                exif=image.getexif()
                text=exif.get_ifd(34665).get(36867) or exif.get(306)
            if text:
                return datetime.datetime.strptime(str(text).strip()[:19],'%Y:%m:%d %H:%M:%S'),'the camera date inside the picture'
        except Exception:
            pass
    return datetime.datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0),'the file date'


def copy_named_by_date(folder):
    import shutil
    source=Path(folder).expanduser().resolve(strict=True)
    if not source.is_dir():raise ValueError('Choose a folder of pictures, audio or video.')
    files=sorted(p for p in source.iterdir() if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in IMAGE_ENDINGS|MEDIA_ENDINGS)
    if not files:raise ValueError('That folder has no pictures, audio or video files.')
    if len(files)>5000:raise ValueError('At most 5000 files at a time.')
    target=source.parent/(source.name+' by date');number=1
    while target.exists():
        number+=1;target=source.parent/('%s by date %d'%(source.name,number))
    target.mkdir()
    rows,used=[],set()
    for path in files:
        when,how=taken_at(path)
        stem=when.strftime('%Y-%m-%d %H.%M.%S');name=stem+path.suffix.lower();count=1
        while name in used:
            count+=1;name='%s (%d)%s'%(stem,count,path.suffix.lower())
        used.add(name)
        shutil.copy2(path,target/name)
        rows.append({'from':path.name,'to':name,'date_from':how})
    return {'status':'completed','folder':str(target),'copied':len(rows),'files':rows,'summary':'Copied %d files into a new folder named by the date each was taken; the originals were not touched.'%len(rows)}


def run(args):
    try:
        if isinstance(args,dict) and args.get('action')=='copy_named_by_date':return copy_named_by_date(args.get('folder') or args.get('path') or '')
        if not isinstance(args,dict) or not isinstance(args.get('path'),str):raise ValueError('Choose an existing image, audio or video file.')
        path=Path(args['path']).expanduser().resolve(strict=True)
        if not path.is_file() or path.suffix.lower() not in IMAGE_ENDINGS|MEDIA_ENDINGS:raise ValueError('Choose a supported image, audio or video file.')
        if args.get('action')=='inspect':
            metadata=inspect(path)
            if metadata['kind']=='media':
                metadata['secondary_parser_observations']=optional_media_checks(path)
            return {'status':'completed','metadata':metadata,'summary':'Read embedded metadata; original unchanged. Parser observations do not verify complete file integrity.'}
        if args.get('action')=='conformance':
            return {'status':'completed','conformance':conformance(path,args.get('rules')),'summary':'Ran MediaConch checks; original unchanged. This is not a playback test.'}
        if args.get('action')=='clean':return clean(path)
        raise ValueError('Choose inspect, conformance, clean or copy_named_by_date.')
    except (ValueError,KeyError,TypeError,OSError,ImportError,subprocess.SubprocessError) as error:
        return {'status':'problem','problem':str(error)}
