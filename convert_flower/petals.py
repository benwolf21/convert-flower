"""The seven petals: what each accepts and what it can do."""
from . import archives, data, documents, identify, images, privacy, sound, video

IMAGE = {'.jpg', '.jpeg', '.png', '.heic', '.heif', '.webp', '.tif', '.tiff', '.bmp', '.gif'}
MOVIES = {'.mp4', '.mov', '.m4v', '.mkv', '.avi', '.webm', '.mpg', '.mpeg'}
SUBTITLES = {'.srt', '.vtt'}
VIDEO = MOVIES | SUBTITLES
AUDIO = {'.wav', '.mp3', '.aif', '.aiff', '.flac', '.m4a', '.aac', '.ogg', '.opus', '.caf'}
ARCHIVE = {'.zip', '.7z', '.tar', '.gz', '.tgz', '.zst', '.rar', '.bz2', '.xz'}
DATA = {'.csv', '.tsv', '.json', '.yaml', '.yml', '.toml', '.xml', '.txt'}
DOCS = {'.md', '.markdown', '.html', '.htm', '.docx', '.odt', '.rtf', '.epub', '.txt', '.rst', '.tex', '.doc'}


def opt(name, label, kind='text', default='', choices=None):
    return {'name': name, 'label': label, 'kind': kind, 'default': default, 'choices': choices or []}


PETALS = [
    {'id': 'images', 'title': 'Images', 'color': '#e8647c', 'accepts': IMAGE, 'run': images.run, 'actions': [
        {'id': 'convert_format', 'label': 'Convert', 'options': [opt('to', 'To', 'choice', 'jpeg', ['jpeg', 'png', 'tiff', 'heic'])]},
        {'id': 'resize', 'label': 'Resize', 'options': [opt('width', 'Width in pixels', 'number', 1200)]},
        {'id': 'watermark', 'label': 'Watermark', 'options': [opt('text', 'Text', 'text', '© 2026'), opt('position', 'Where', 'choice', 'bottom_right', ['bottom_right', 'bottom_left', 'top_right', 'top_left', 'center'])]},
        {'id': 'optimize_png', 'label': 'Shrink PNG', 'options': []},
        {'id': 'sharpness', 'label': 'Sharpness score', 'options': []}]},
    {'id': 'video', 'title': 'Video', 'color': '#8b6cf0', 'accepts': VIDEO, 'run': video.run, 'actions': [
        {'id': 'trim', 'label': 'Trim', 'options': [opt('start', 'Start', 'text', '00:00:00'), opt('end', 'End', 'text', '00:00:10')], 'only': MOVIES},
        {'id': 'compress', 'label': 'Compress', 'options': [opt('quality', 'Quality', 'choice', 'medium', ['high', 'medium', 'low'])], 'only': MOVIES},
        {'id': 'gif', 'label': 'Make a GIF', 'options': [opt('start', 'Start', 'text', '00:00:00'), opt('end', 'End', 'text', '00:00:04')], 'only': MOVIES},
        {'id': 'audio', 'label': 'Take the audio', 'options': [], 'only': MOVIES},
        {'id': 'rotate', 'label': 'Rotate', 'options': [opt('degrees', 'Degrees', 'choice', '90', ['90', '180', '270'])], 'only': MOVIES},
        {'id': 'speed', 'label': 'Speed', 'options': [opt('factor', 'Factor', 'number', 2)], 'only': MOVIES},
        {'id': 'mute', 'label': 'Remove sound', 'options': [], 'only': MOVIES},
        {'id': 'subtitle_shift', 'label': 'Shift subtitles', 'options': [opt('shift', 'Seconds (negative = earlier)', 'number', 1.5)], 'only': SUBTITLES},
        {'id': 'subtitle_convert', 'label': 'SRT ⇄ VTT', 'options': [], 'only': SUBTITLES}]},
    {'id': 'audio', 'title': 'Audio', 'color': '#f2a541', 'accepts': AUDIO | {'.mp4', '.mov', '.m4v', '.mkv', '.webm'}, 'run': sound.run, 'actions': [
        {'id': 'convert', 'label': 'Convert', 'options': [opt('to', 'To', 'choice', 'mp3', list(sound.CODECS))]},
        {'id': 'checked_export', 'label': 'Checked WAV/AIFF', 'options': [opt('container', 'Format', 'choice', 'wav', ['wav', 'aiff']), opt('bits', 'Bits', 'choice', '24', ['16', '24']), opt('rate', 'Sample rate (0 keeps it)', 'number', 0)]}]},
    {'id': 'archives', 'title': 'Archives', 'color': '#3bb3a0', 'accepts': ARCHIVE | {'*'}, 'run': archives.run, 'actions': [
        {'id': 'extract', 'label': 'Extract safely', 'options': [], 'only': ARCHIVE},
        {'id': 'zip', 'label': 'Make a ZIP', 'options': []},
        {'id': '7z', 'label': 'Make a 7Z', 'options': []},
        {'id': 'gzip', 'label': 'Make a TAR.GZ', 'options': []},
        {'id': 'bag', 'label': 'Preserve (BagIt)', 'options': []}]},
    {'id': 'data', 'title': 'Text & data', 'color': '#4a90e2', 'accepts': DATA, 'run': data.run, 'actions': [
        {'id': 'clean_csv', 'label': 'Clean a CSV', 'options': [], 'only': {'.csv', '.tsv'}},
        {'id': 'inspect_table', 'label': 'Inspect a table', 'options': [], 'only': {'.csv', '.tsv'}},
        {'id': 'csv_to_json', 'label': 'CSV to JSON', 'options': [], 'only': {'.csv', '.tsv'}},
        {'id': 'csv_to_xlsx', 'label': 'CSV to Excel', 'options': [], 'only': {'.csv', '.tsv'}},
        {'id': 'json_to_csv', 'label': 'JSON to CSV', 'options': [], 'only': {'.json'}},
        {'id': 'format_json', 'label': 'Tidy JSON', 'options': [], 'only': {'.json'}},
        {'id': 'json_to_yaml', 'label': 'JSON to YAML', 'options': [], 'only': {'.json'}},
        {'id': 'yaml_to_json', 'label': 'YAML to JSON', 'options': [], 'only': {'.yaml', '.yml'}},
        {'id': 'toml_to_json', 'label': 'TOML to JSON', 'options': [], 'only': {'.toml'}},
        {'id': 'xml_to_json', 'label': 'XML to JSON', 'options': [], 'only': {'.xml'}},
        {'id': 'unique_lines', 'label': 'Remove duplicate lines', 'options': [], 'only': {'.txt'}},
        {'id': 'count_words', 'label': 'Count words', 'options': [], 'only': {'.txt'}}]},
    {'id': 'documents', 'title': 'Documents', 'color': '#c9a27e', 'accepts': DOCS, 'run': documents.run, 'actions': [
        {'id': 'convert', 'label': 'Convert', 'options': [opt('to', 'To', 'choice', 'docx', list(documents.PANDOC_OUT))]}]},
    {'id': 'privacy', 'title': 'Privacy', 'color': '#5cbf8a', 'accepts': privacy.IMAGE_ENDINGS | privacy.MEDIA_ENDINGS, 'run': privacy.run, 'actions': [
        {'id': 'inspect', 'label': 'See hidden data', 'options': []},
        {'id': 'clean', 'label': 'Save a clean copy', 'options': [], 'only': {'.jpg', '.jpeg', '.png', '.webp'} | privacy.MEDIA_ENDINGS}]},
]
BY_ID = {p['id']: p for p in PETALS}


def petals_for(path):
    ending = '.' + str(path).rsplit('.', 1)[-1].lower() if '.' in str(path) else ''
    found = []
    for p in PETALS:
        if ending in p['accepts'] or '*' in p['accepts']:
            actions = [a for a in p['actions'] if not a.get('only') or ending in a['only']]
            if actions:
                found.append({'id': p['id'], 'actions': [a['id'] for a in actions]})
    return found


def describe():
    return [{'id': p['id'], 'title': p['title'], 'color': p['color'],
             'actions': [{k: v for k, v in a.items() if k != 'only'} for a in p['actions']]} for p in PETALS]


def run(petal, action, path, options=None):
    if petal not in BY_ID:
        return {'status': 'problem', 'problem': 'Unknown petal: ' + petal}
    args = dict(options or {}, action=action, path=str(path))
    if action == 'subtitle_convert' and 'to' not in args:
        args['to'] = 'vtt' if str(path).lower().endswith('.srt') else 'srt'
    if petal == 'video' and action in ('rotate',) and 'degrees' in args:
        args['degrees'] = int(args['degrees'])
    for key in ('width', 'factor', 'rate', 'bits', 'shift'):
        if key in args and isinstance(args[key], str) and args[key].lstrip('-').replace('.', '', 1).isdigit():
            args[key] = float(args[key]) if '.' in args[key] else int(args[key])
    return BY_ID[petal]['run'](args)


def identify_file(path):
    try:
        return identify.inspect(str(path))
    except (OSError, ValueError) as error:
        return {'status': 'problem', 'summary': str(error)}
