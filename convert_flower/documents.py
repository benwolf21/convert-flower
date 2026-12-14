"""Documents petal: converts between Markdown, HTML, Word, OpenDocument, RTF, EPUB and plain text."""
import shutil
import subprocess
from pathlib import Path

PANDOC_IN = {'.md': 'markdown', '.markdown': 'markdown', '.html': 'html', '.htm': 'html', '.docx': 'docx', '.odt': 'odt',
             '.rtf': 'rtf', '.epub': 'epub', '.txt': 'markdown', '.rst': 'rst', '.tex': 'latex'}
PANDOC_OUT = {'md': ('gfm', '.md'), 'html': ('html', '.html'), 'docx': ('docx', '.docx'), 'odt': ('odt', '.odt'),
              'rtf': ('rtf', '.rtf'), 'epub': ('epub', '.epub'), 'txt': ('plain', '.txt')}
TEXTUTIL = {'txt': 'txt', 'html': 'html', 'rtf': 'rtf', 'docx': 'docx', 'odt': 'odt'}
TEXTUTIL_IN = {'.txt', '.rtf', '.html', '.htm', '.doc', '.docx', '.odt', '.webarchive'}


def sibling(source, suffix):
    target = source.with_name('%s converted%s' % (source.stem, suffix))
    n = 2
    while target.exists():
        target = source.with_name('%s converted %d%s' % (source.stem, n, suffix)); n += 1
    return target


def convert(path, to):
    source = Path(path).expanduser().resolve(strict=True)
    to = str(to or '').lower().lstrip('.')
    if to not in PANDOC_OUT:
        raise ValueError('Choose one of: ' + ', '.join(PANDOC_OUT) + '.')
    suffix = PANDOC_OUT[to][1]
    if source.suffix.lower() == suffix:
        raise ValueError('The file is already %s.' % to.upper())
    target = sibling(source, suffix)
    pandoc, textutil = shutil.which('pandoc'), shutil.which('textutil')
    if pandoc and source.suffix.lower() in PANDOC_IN:
        cmd, used = [pandoc, str(source), '-f', PANDOC_IN[source.suffix.lower()], '-t', PANDOC_OUT[to][0], '-o', str(target), '--standalone'], 'pandoc'
    elif textutil and source.suffix.lower() in TEXTUTIL_IN and to in TEXTUTIL:
        cmd, used = [textutil, '-convert', TEXTUTIL[to], str(source), '-output', str(target)], 'textutil'
    else:
        raise ValueError('This conversion needs pandoc (brew install pandoc).')
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if done.returncode or not target.exists() or not target.stat().st_size:
        target.unlink(missing_ok=True)
        raise ValueError('The conversion failed: ' + (done.stderr.strip()[:300] or 'no output was written.'))
    return {'status': 'completed', 'output': str(target), 'outputs': [str(target)], 'tool': used,
            'summary': 'Saved a %s copy with %s; the original is unchanged.' % (to.upper(), used)}


def run(args):
    try:
        if args.get('action') != 'convert':
            raise ValueError('Choose convert.')
        return convert(args.get('path'), args.get('to'))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        return {'status': 'problem', 'problem': str(error)}
