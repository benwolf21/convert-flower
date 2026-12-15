"""Convert Flower structured-data operations; input files and earlier results stay intact."""
from contextlib import closing, contextmanager
import csv
import datetime
from decimal import Decimal, InvalidOperation
import io
import json
import math
import os
from pathlib import Path
import re
import resource
import sqlite3
import subprocess
import sys
import tempfile

NAME = 'data_formats'
MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 100000
MAX_TABLE_BYTES = 64 * 1024 * 1024
MAX_TABLE_ROWS = 1000000
MAX_TABLE_OUTPUT_BYTES = 128 * 1024 * 1024
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
MAX_CHANGES = 10000
# csv.writer quotes cells containing either character of its record terminator.
# LF alone lets a bare CR escape the cell and start a new row on reimport.
RECORD_END = '\r\n'
DATE_FORMATS = {'%Y-%m-%d', '%m/%d/%Y', '%d/%m/%Y', '%Y/%m/%d'}


def source_file(value, maximum=None):
    maximum = MAX_BYTES if maximum is None else maximum
    if not isinstance(value, str) or not value:
        raise ValueError('Choose an existing data file.')
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file() or path.stat().st_size > maximum:
        raise ValueError('Choose a regular data file no larger than %d MiB.' % (maximum // (1024 * 1024)))
    return path


def read_text(path):
    # Read a bounded snapshot even if a different process appends during the read.
    with path.open('rb') as source:
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('The input grew beyond the 4 MiB limit.')
    return data.decode('utf-8-sig')


def json_data(path, *, numbers_as_text=False):
    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key[:100])
            result[key] = value
        return result
    def number(value):
        raise ValueError('Nonfinite JSON number: ' + value)
    def integer_text(token):
        int(token)  # Preserve the runtime's integer digit limit.
        return token

    def decimal_value(token):
        # Retain the existing overflow policy, but never use the rounded float as data.
        if not math.isfinite(float(token)):
            raise ValueError('JSON number exceeds the supported range.')
        if numbers_as_text:
            return token
        try:
            return Decimal(token)
        except InvalidOperation as error:
            raise ValueError('JSON exponent exceeds the supported range.') from error

    return json.loads(read_text(path), object_pairs_hook=pairs, parse_constant=number,
                      parse_int=integer_text if numbers_as_text else int, parse_float=decimal_value)


def json_chunks(value, indent=''):
    """Stream containers so exact decimals remain JSON numbers, never quoted strings."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError('Nonfinite JSON number.')
        token = str(value)
        # Decimal('1e0') prints as 1. Keep it distinct from integer 1 on reload.
        yield token if '.' in token or 'E' in token else token + '.0'
    elif isinstance(value, (list, dict)):
        mapping = isinstance(value, dict)
        yield '{' if mapping else '['
        child = indent + '  '
        for index, item in enumerate(value):
            yield (',\n' if index else '\n') + child
            if mapping:
                yield json.dumps(item, ensure_ascii=False) + ': '
                item = value[item]
            yield from json_chunks(item, child)
        if value:
            yield '\n' + indent
        yield '}' if mapping else ']'
    else:
        yield json.dumps(value, ensure_ascii=False, allow_nan=False)


def encoded(value):
    chunks = []; total = 1
    for chunk in json_chunks(value):
        total += len(chunk.encode('utf-8'))
        if total > MAX_OUTPUT_BYTES: raise ValueError('The output exceeds 16 MiB; choose a smaller input.')
        chunks.append(chunk)
    return ''.join(chunks) + '\n'


def publish(source, label, suffix, text):
    with tempfile.TemporaryDirectory(prefix='.convert-data-', dir=source.parent) as folder:
        staged = Path(folder) / 'result'
        with staged.open('wb') as output:
            if isinstance(text, str): text = text.encode('utf-8')
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        return publish_staged(source, label, suffix, staged)


def publish_staged(source, label, suffix, staged):
    for index in range(1, 10001):
        path = source.with_name(source.stem + ' (' + label + ('' if index == 1 else ' ' + str(index)) + ')' + suffix)
        try:
            os.link(staged, path)
            return str(path)
        except FileExistsError:
            continue
    raise ValueError('Too many existing output names.')


def same_json(left, right):
    # Python considers True, 1 and Decimal('1.0') equal, even inside arrays.
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(same_json(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same_json(left[k], right[k]) for k in left)
    return left == right


def compare(before, after):
    changes = []
    truncated = [False]
    def walk(old, new, pointer):
        if len(changes) >= MAX_CHANGES:
            truncated[0] = True
            return
        if isinstance(old, dict) and isinstance(new, dict):
            for key in sorted(set(old) | set(new)):
                target = pointer + '/' + key.replace('~', '~0').replace('/', '~1')
                if key not in new:
                    change = {'op': 'remove', 'path': target, 'before': old[key]}
                elif key not in old:
                    change = {'op': 'add', 'path': target, 'after': new[key]}
                else:
                    walk(old[key], new[key], target)
                    continue
                if len(changes) >= MAX_CHANGES:
                    truncated[0] = True
                    break
                changes.append(change)
        elif not same_json(old, new):
            changes.append({'op': 'replace', 'path': pointer, 'before': old, 'after': new})
    walk(before, after, '')
    return {'equal': before == after and type(before) is type(after) and not changes,
            'changes': changes, 'truncated': truncated[0],
            'comparison': 'Object order ignored; arrays retain order and are reported as whole-array replacements. Paths use JSON Pointer escaping. A report is not automatically applied.'}


def filter_json(path, expression):
    if not isinstance(expression, str) or not 1 <= len(expression) <= 1000:
        raise ValueError('Give a jq filter of 1 to 1,000 characters.')
    if sys.platform != 'darwin' or not os.path.isfile('/usr/bin/jq'):
        raise ValueError('The installed Mac JSON filter is unavailable; no download was started.')
    content = encoded(json_data(path))
    with tempfile.TemporaryDirectory(prefix='convert-data-jq-') as folder:
        work = Path(folder).resolve()
        profile = '(version 1)(deny default)(allow process-exec (literal "/usr/bin/jq"))(allow process-fork)(allow sysctl-read)(allow mach-lookup)(allow file-read* (subpath "/System") (subpath "/usr/lib") (literal "/usr/bin/jq") (literal "/dev/null") (literal "/") (subpath ' + json.dumps(str(work)) + '))(allow file-write* (subpath ' + json.dumps(str(work)) + '))'
        def limits():
            resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
            resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
        output, errors = work / 'output', work / 'errors'
        with output.open('wb') as out, errors.open('wb') as err:
            result = subprocess.run(['/usr/bin/sandbox-exec', '-p', profile, '/usr/bin/jq', '-c', '-L', str(work), '--', expression],
                                    input=content.encode('utf-8'), stdout=out, stderr=err, timeout=5,
                                    cwd=work, env={'PATH': '/usr/bin:/bin', 'HOME': str(work), 'TMPDIR': str(work)}, preexec_fn=limits)
        if result.returncode:
            raise ValueError('The JSON filter did not finish: ' + errors.read_bytes()[:800].decode('utf-8', 'replace'))
        text = output.read_text(encoding='utf-8')
        rows = text.splitlines()
        if len(rows) > MAX_ROWS:
            raise ValueError('The filter returned over 100,000 values.')
        for row in rows:
            json.loads(row)
        return text, {'values': len(rows), 'filter': expression, 'engine': 'installed /usr/bin/jq',
                      'limits': 'No network/private-file reads; scrubbed environment; 3 CPU seconds, 5 wall seconds and 8 MiB output limit.'}


def table_rows(path, delimiter=None):
    delimiter = delimiter or ('\t' if path.suffix.lower() == '.tsv' else ',')
    if delimiter not in (',','\t',';'):raise ValueError('Choose comma, tab or semicolon.')
    reader=csv.reader(io.StringIO(read_text(path),newline=''),delimiter=delimiter,strict=True)
    headers=next(reader,None)
    if not headers or len(headers)>1000 or any(not value for value in headers) or len(set(headers))!=len(headers):
        raise ValueError('Tables need 1 to 1,000 nonempty, distinct column names.')
    rows=[]
    for values in reader:
        if not values:continue
        if len(values)!=len(headers):raise ValueError('A table row has a different number of fields from its header.')
        if len(rows)>=MAX_ROWS:raise ValueError('The table exceeds 100,000 rows.')
        rows.append(dict(zip(headers,values)))
    return headers,rows


def write_table(headers, rows):
    output=io.StringIO(newline='');total=0;count=0
    def write(values):
        nonlocal total
        row=io.StringIO(newline='');csv.writer(row,lineterminator=RECORD_END).writerow(values)
        value=row.getvalue();total+=len(value.encode('utf-8'))
        if total>MAX_OUTPUT_BYTES:raise ValueError('The table output exceeds 16 MiB.')
        output.write(value)
    write(headers)
    for row in rows:
        if count>=MAX_ROWS:raise ValueError('The result exceeds 100,000 rows; no partial table was saved.')
        write([row.get(key,'') for key in headers]);count+=1
    return output.getvalue(),count


def table_revision(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def table_snapshot(path, destination):
    before = table_revision(path)
    total = 0
    with path.open('rb') as source, destination.open('wb') as output:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_TABLE_BYTES:
                raise ValueError('The table exceeds the 64 MiB input limit.')
            output.write(chunk)
    if table_revision(path) != before:
        raise ValueError('The table changed during reading; no output was accepted.')
    return before


@contextmanager
def table_stream(path, delimiter=None):
    delimiter = delimiter or ('\t' if path.suffix.lower() == '.tsv' else ',')
    if delimiter not in (',', '\t', ';'):
        raise ValueError('Choose comma, tab or semicolon.')
    with path.open(encoding='utf-8-sig', newline='') as source:
        reader = csv.reader(source, delimiter=delimiter, strict=True)
        headers = next(reader, None)
        if not headers or len(headers) > 1000 or any(not name for name in headers) or len(set(headers)) != len(headers):
            raise ValueError('Tables need 1 to 1,000 nonempty, distinct column names.')
        def rows():
            count = 0
            for values in reader:
                if not values:
                    continue
                if len(values) != len(headers):
                    raise ValueError('A table row has a different number of fields from its header.')
                count += 1
                if count > MAX_TABLE_ROWS:
                    raise ValueError('The table exceeds the 1,000,000 row limit.')
                yield values
        yield headers, rows()


class TableOutput:
    def __init__(self, output):
        self.output = output
        self.bytes = 0

    def write(self, text):
        self.bytes += len(text.encode('utf-8'))
        if self.bytes > MAX_TABLE_OUTPUT_BYTES:
            raise ValueError('The table output exceeds 128 MiB; no partial result was saved.')
        return self.output.write(text)


def _join_key(value):
    """Use the empty-key sentinel for whitespace only. Keep populated IDs exact."""
    return value if value.strip() else ''


def check_join(path, other, args, folder):
    """Require one lookup row per source record without expanding the join."""
    with table_stream(path, args.get('delimiter')) as (headers, rows), \
            table_stream(other, args.get('other_delimiter')) as (lookup, contacts), \
            closing(sqlite3.connect(str(folder / 'counts.sqlite'))) as db:
        key = args.get('key')
        other_key = args.get('other_key') or key
        if key not in headers:
            raise ValueError('Source column not found. Check --key.')
        if other_key not in lookup:
            raise ValueError('Lookup column not found. Check --other-key.')
        left, right = headers.index(key), lookup.index(other_key)
        expected, actual = args.get('expected_column'), args.get('actual_column')
        verify = expected is not None or actual is not None
        if verify:
            if expected is None or actual is None:
                raise ValueError('Use --expected-column and --actual-column together.')
            if expected not in headers or actual not in lookup:
                raise ValueError('Check --expected-column in the source and --actual-column in the lookup.')
            if expected == key or actual == other_key:
                raise ValueError('Choose comparison columns separate from the join keys.')
            expected_index, actual_index = headers.index(expected), lookup.index(actual)

        # Keep only one candidate per distinct key. A second row makes the
        # assignment ambiguous even if both rows contain the same contact.
        db.execute('CREATE TABLE counts (key TEXT PRIMARY KEY, n INTEGER NOT NULL, candidate TEXT) WITHOUT ROWID')
        db.executemany('INSERT INTO counts VALUES (?, 1, ?) '
                       'ON CONFLICT(key) DO UPDATE SET n=n+1, candidate=NULL',
                       ((row[right], row[actual_index] if verify else None)
                        for row in contacts if _join_key(row[right])))
        details = dict(records=0, unique_match=0, missing=0, ambiguous=0,
                       missing_examples=[], ambiguous_examples=[])
        if verify:
            details.update(verified=0, mismatched=0, mismatched_examples=[])
        for number, row in enumerate(rows, 1):
            details['records'] = number
            match = db.execute('SELECT n,candidate FROM counts WHERE key=?', (row[left],)).fetchone()
            if match and match[0] == 1:
                details['unique_match'] += 1
                if not verify:
                    continue
                value = row[expected_index]
                if value.strip() and value == match[1]:
                    details['verified'] += 1
                    continue
                category = 'mismatched'
            else:
                category = 'ambiguous' if match else 'missing'
            details[category] += 1
            examples = details[category + '_examples']
            if len(examples) < 5:
                examples.append(number)
        if not details['records']:
            return {'status': 'review', 'details': details, 'summary': 'No source records to check.'}
        if verify:
            if details['verified'] != details['records']:
                return {'status': 'review', 'details': details,
                        'summary': 'Check missing, ambiguous or mismatched assignments before importing.'}
            return {'status': 'completed', 'details': details,
                    'summary': 'Each record has one match with the expected value.'}
        if details['missing'] or details['ambiguous']:
            return {'status': 'review', 'details': details,
                    'summary': 'Review the missing or ambiguous matches.'}
        return {'status': 'completed', 'details': details, 'summary': 'Each record has one match.'}


def join_tables(path, other, args, output, folder):
    with table_stream(path, args.get('delimiter')) as (left_headers, left), \
            table_stream(other, args.get('other_delimiter')) as (right_headers, right), \
            closing(sqlite3.connect(str(folder / 'join.sqlite'))) as database:
        key, other_key, kind = args.get('key'), args.get('other_key') or args.get('key'), args.get('join', 'left')
        if key not in left_headers or other_key not in right_headers:
            raise ValueError('Name an existing join column in each table.')
        if kind not in ('left', 'inner', 'right', 'full'):
            raise ValueError('Choose left, inner, right or full join.')
        expand = args.get('expand_duplicates', False)
        if not isinstance(expand, bool):
            raise ValueError('Duplicate expansion must be an explicit boolean.')
        database.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA temp_store=FILE; PRAGMA cache_size=-4096; CREATE TABLE right_rows (position INTEGER PRIMARY KEY, key TEXT, cells TEXT); CREATE TABLE left_keys (key TEXT PRIMARY KEY);')
        left_column, right_column = left_headers.index(key), right_headers.index(other_key)
        database.executemany('INSERT INTO right_rows VALUES (?,?,?)',
            ((index, _join_key(row[right_column]), json.dumps(row, ensure_ascii=False))
             for index, row in enumerate(right)))
        database.execute('CREATE INDEX right_keys ON right_rows(key,position)')
        if not expand and database.execute("SELECT 1 FROM right_rows WHERE key != '' GROUP BY key HAVING COUNT(*) > 1 LIMIT 1").fetchone():
            raise ValueError('Duplicate join keys would multiply rows; explicit expansion is required.')
        headers, mapping, right_columns = list(left_headers), {}, []
        for index, column in enumerate(right_headers):
            if column == other_key and column == key:
                continue
            name = column
            while name in headers:
                name = 'right_' + name
            headers.append(name)
            mapping[column] = name
            right_columns.append(index)
        writer = csv.writer(output, lineterminator=RECORD_END)
        writer.writerow(headers)
        count = 0
        def write(a, b):
            nonlocal count
            count += 1
            if count > MAX_TABLE_ROWS:
                raise ValueError('The result exceeds 1,000,000 rows; no partial table was saved.')
            cells = list(a) if a is not None else [''] * len(left_headers)
            if a is None:
                cells[left_column] = b[right_column]
            cells.extend(b[index] if b is not None else '' for index in right_columns)
            writer.writerow(cells)
        right_rows = database.execute('SELECT COUNT(*) FROM right_rows').fetchone()[0]
        left_rows = unmatched_left = matched_right = matched_pairs = 0
        insert_key = ('INSERT OR IGNORE' if expand else 'INSERT') + ' INTO left_keys VALUES (?)'
        for row in left:
            left_rows += 1
            value = _join_key(row[left_column])
            matches = 0
            if value:
                try:
                    first_occurrence = database.execute(insert_key, (value,)).rowcount == 1
                except sqlite3.IntegrityError:
                    raise ValueError('Duplicate join keys would multiply rows; explicit expansion is required.') from None
                for cells, in database.execute('SELECT cells FROM right_rows WHERE key=? ORDER BY position', (value,)):
                    write(row, json.loads(cells))
                    matches += 1
                # A repeated left key creates more pairs but covers no new right rows.
                if first_occurrence:
                    matched_right += matches
                matched_pairs += matches
            if not matches:
                unmatched_left += 1
                if kind in ('left', 'full'):
                    write(row, None)
        if kind in ('right', 'full'):
            for cells, in database.execute("SELECT cells FROM right_rows WHERE key='' OR NOT EXISTS (SELECT 1 FROM left_keys WHERE left_keys.key=right_rows.key) ORDER BY position"):
                write(None, json.loads(cells))
        return {'rows': count, 'join': kind, 'key': key, 'other_key': other_key, 'right_column_names': mapping,
                'left_rows': left_rows, 'right_rows': right_rows, 'matched_pairs': matched_pairs,
                'unmatched_left': unmatched_left, 'unmatched_right': right_rows - matched_right,
                'duplicate_expansion': expand, 'engine': 'streamed CSV with disposable SQLite index',
                'matching': 'Exact text, including leading zeros and whitespace; empty keys never match.'}


def csv_to_json(path, args, output):
    with table_stream(path, args.get('delimiter')) as (headers, rows):
        output.write('[')
        count = 0
        for values in rows:
            output.write((',' if count else '') + '\n  ' + json.dumps(dict(zip(headers, values)), ensure_ascii=False))
            count += 1
        output.write('\n]\n')
        return {'rows': count, 'columns': headers,
                'values': 'All CSV values remain strings; empty cells stay empty strings. No number or date guessing.'}


def large_table_action(path, args):
    action = args['action']
    read_only = action in ('inspect_table', 'check_join')
    with tempfile.TemporaryDirectory(prefix='.convert-data-', dir=None if read_only else path.parent) as temporary:
        folder = Path(temporary)
        snapshot = folder / ('left' + path.suffix)
        sources = [(path, table_snapshot(path, snapshot))]
        other = None
        if action in ('join_tables', 'check_join'):
            original = source_file(args.get('other'), MAX_TABLE_BYTES)
            other = folder / ('right' + original.suffix)
            sources.append((original, table_snapshot(original, other)))
        if action == 'check_join':
            result = check_join(snapshot, other, args, folder)
        elif action == 'inspect_table':
            with table_stream(snapshot, args.get('delimiter')) as (headers, rows):
                count = sum(1 for _ in rows)
            result = {'status': 'completed', 'columns': headers, 'records': count,
                      'summary': 'Read %d records. Choose which columns to use; nothing was saved.' % count}
        else:
            staged = folder / 'result'
            with staged.open('w', encoding='utf-8', newline='') as output:
                bounded = TableOutput(output)
                if action == 'join_tables':
                    details = join_tables(snapshot, other, args, bounded, folder)
                    label, suffix = 'joined', '.csv'
                else:
                    details = csv_to_json(snapshot, args, bounded)
                    label, suffix = 'records', '.json'
                output.flush()
                os.fsync(output.fileno())
            result = {'status': 'completed', 'details': details}
        if any(table_revision(original) != before for original, before in sources):
            raise ValueError('A source table changed during processing; no output was accepted.')
        if not read_only:
            output = publish_staged(path, label, suffix, staged)
            result.update(output=output, outputs=[output], summary='Saved a new ' + label + ' copy beside ' + path.name + '. Originals were not changed. ' +
                          ('Output rows: %(rows)d. Matched pairs: %(matched_pairs)d. Unmatched left: %(unmatched_left)d. '
                           'Unmatched right: %(unmatched_right)d. Empty keys never match.' % details
                           if action == 'join_tables' else 'Cell values remain text, including leading zeros and formula-like text.'))
        return result


def json_to_csv(path):
    rows=json_data(path, numbers_as_text=True)
    if not isinstance(rows,list) or not rows or len(rows)>MAX_ROWS or any(not isinstance(row,dict) for row in rows):
        raise ValueError('CSV export needs a nonempty JSON array of objects with at most 100,000 rows.')
    headers=[];seen=set()
    for row in rows:
        for key in row:
            if not key:raise ValueError('CSV export needs nonempty column names.')
            if key not in seen:
                headers.append(key);seen.add(key)
                if len(headers)>1000:raise ValueError('CSV export exceeds 1,000 columns.')
    if not headers:raise ValueError('CSV export needs column names.')
    empty=[0]
    def flattened():
        for row in rows:
            result={}
            for key in headers:
                value=row.get(key)
                if value is None:result[key]='';empty[0]+=1
                elif isinstance(value,str):result[key]=value
                elif isinstance(value,(int,float,bool)):result[key]=json.dumps(value,allow_nan=False)
                else:raise ValueError('Nested arrays or objects need an explicit flattening choice before CSV export.')
            yield result
    text,count=write_table(headers,flattened())
    return text,{'rows':count,'columns':headers,'null_or_missing_cells_to_empty':empty[0],
                 'conversion':'CSV stores text: numbers/booleans become text, null or missing cells become empty. JSON types are not preserved by CSV.'}


# Match whole contact labels. Substrings like "tel" in "Hotel" can erase rows.
PHONE_HEADER = re.compile(
    r'(?:(?:home|work|contact|cell|mobile|office)_)?'
    r'(?:phone|telephone|téléphone|tel\.?|tél\.?|mobile|cell)(?:_(?:number|no\.?|#))?', re.I)
EMAIL_HEADER = re.compile(r'(?:(?:home|work|contact|personal)_)?(?:e[-_]?mail|mail)(?:_address)?', re.I)


def phone_key(value):
    # Keep country prefixes and the international + marker. Compare annotations
    # and extensions literally rather than folding their digits into the number.
    if re.fullmatch(r'\+?[0-9(][0-9(). -]*', value) and re.search(r'[0-9]', value):
        return re.sub(r'[(). -]', '', value)
    return value


LINE_BREAK = re.compile(r'[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]')


def clean_csv(path, args):
    delimiter = args.get('delimiter') or ('\t' if path.suffix.lower() == '.tsv' else ',')
    if delimiter not in (',', '\t', ';'):
        raise ValueError('Choose comma, tab or semicolon as the delimiter.')
    reader = csv.reader(io.StringIO(read_text(path), newline=''), delimiter=delimiter, strict=True)
    original = next(reader, None)
    if not original or len(original)>1000:
        raise ValueError('The table needs 1 to 1,000 header columns.')
    headers = [re.sub(r'\s+', '_', value.strip()) for value in original]
    if any(not value for value in headers) or len(set(headers)) != len(headers):
        raise ValueError('Headers become empty or duplicated after cleanup; name them distinctly first.')
    columns = args.get('date_columns') or []
    if not isinstance(columns, list) or any(not isinstance(value, str) or (value not in original and value not in headers) for value in columns):
        raise ValueError('Date columns must name original or tidied headers.')
    date_format = args.get('date_format')
    if columns and date_format not in DATE_FORMATS:
        raise ValueError('Choose an explicit source date format; ambiguous dates are never guessed.')
    dates = {original.index(value) if value in original else headers.index(value) for value in columns}
    output = io.StringIO(newline='')
    writer = csv.writer(output, delimiter=delimiter, lineterminator=RECORD_END)
    writer.writerow(headers)
    count = blanks = duplicates = emails = 0
    first_record = {}
    duplicate_examples = []
    email_columns = {i for i, h in enumerate(headers) if EMAIL_HEADER.fullmatch(h)}
    phone_columns = {i for i, h in enumerate(headers) if PHONE_HEADER.fullmatch(h)}
    for row in reader:
        if not row or not any(value.strip() for value in row):
            blanks += 1
            continue
        record = count + duplicates + 1
        if record > MAX_ROWS:
            raise ValueError('The table exceeds 100,000 rows.')
        if len(row) != len(headers):
            raise ValueError('Row %d has a different number of fields than its headers.' % reader.line_num)
        # A quoted cell may contain multiple address or instruction lines.
        # Preserve it verbatim before comparing rows, including indentation.
        row = [value if LINE_BREAK.search(value) else re.sub(r'\s{2,}', ' ', value.strip())
               for value in row]
        for column in dates:
            row[column] = row[column].strip()
            if row[column]:
                row[column] = datetime.datetime.strptime(row[column], date_format).date().isoformat()
        for column in email_columns:
            if re.fullmatch(r'[^@\s]+@[^@\s]+', row[column]) and row[column] != row[column].lower():
                row[column] = row[column].lower(); emails += 1
        key = tuple(phone_key(value) if i in phone_columns else value for i, value in enumerate(row))
        if key in first_record:
            duplicates += 1
            if len(duplicate_examples) < 5:
                duplicate_examples.append(f"{record} matches {first_record[key]}")
            continue
        first_record[key] = record
        writer.writerow(row)
        count += 1
    return output.getvalue(), {'rows_kept': count, 'empty_rows_removed': blanks, 'duplicate_rows_removed': duplicates,
                              'duplicate_examples': duplicate_examples,
                              'emails_lowercased': emails,
                              'headers_renamed': [old + ' → ' + new for old, new in zip(original, headers) if old != new],
                              'dates_normalized': list(columns)}


WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)


def text_lines(action, text, args):
    lines = text.splitlines()
    if action == 'sort_lines':
        order = args.get('order') or 'a_to_z'
        if order not in ('a_to_z', 'z_to_a', 'by_length'):
            raise ValueError('Sort A to Z, Z to A or by length.')
        kept = [l for l in lines if l.strip()]
        if order == 'by_length':
            kept.sort(key=lambda l: (len(l), l.casefold()))
        else:
            kept.sort(key=lambda l: (l.casefold(), l), reverse=order == 'z_to_a')
        return '\n'.join(kept) + '\n', {'lines': len(kept), 'blank_lines_removed': len(lines) - len(kept), 'order': order}, 'sorted', '.txt'
    if action == 'unique_lines':
        seen, kept = set(), []
        for l in lines:
            if l not in seen:
                seen.add(l)
                kept.append(l)
        return '\n'.join(kept) + '\n', {'lines': len(kept), 'repeats_removed': len(lines) - len(kept)}, 'no repeats', '.txt'
    if action == 'trim_lines':
        kept = [' '.join(l.split()) for l in lines]
        kept = [l for l in kept if l]
        return '\n'.join(kept) + '\n', {'lines': len(kept), 'blank_lines_removed': len(lines) - len(kept)}, 'trimmed', '.txt'
    if action == 'join_lines':
        joiner = args.get('joiner', ' ')
        if not isinstance(joiner, str):
            raise ValueError('Give the joiner as text.')
        kept = [l.strip() for l in lines if l.strip()]
        return joiner.join(kept) + '\n', {'lines_joined': len(kept)}, 'joined', '.txt'
    if action == 'count_words':
        words = [w.casefold() for w in WORD.findall(text)]
        counts = {}
        for w in words:
            counts[w] = counts.get(w, 0) + 1
        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        details = {'words': len(words), 'different_words': len(counts), 'lines': len(lines), 'characters': len(text),
                   'most_used': [{'word': w, 'times': n} for w, n in ranked[:20]]}
        body = 'Words: %d\nDifferent words: %d\nLines: %d\nCharacters: %d\n\n' % (len(words), len(counts), len(lines), len(text))
        body += '\n'.join('%s\t%d' % (w, n) for w, n in ranked) + '\n'
        return body, details, 'word count', '.txt'
    raise ValueError('Choose a text action.')


def run(args):
    try:
        if not isinstance(args, dict):
            raise ValueError('Supply the data action and file as an object.')
        action = args.get('action')
        streaming = action in ('inspect_table', 'check_join', 'join_tables', 'csv_to_json')
        path = source_file(args.get('path'), MAX_TABLE_BYTES if streaming else MAX_BYTES)
        if streaming:
            return large_table_action(path, args)
        details = {}
        if action in ('yaml_to_json', 'json_to_yaml', 'toml_to_json', 'xml_to_json', 'json_to_xml'):
            from .structured import convert
            text, details, suffix = convert(action, read_text(path), MAX_OUTPUT_BYTES)
            label = 'converted'
        elif action in ('sort_lines', 'unique_lines', 'trim_lines', 'join_lines', 'count_words'):
            text, details, label, suffix = text_lines(action, read_text(path), args)
        elif action == 'format_json':
            text = encoded(json_data(path)); label = 'formatted'; suffix = '.json'
        elif action == 'compare_json':
            other = source_file(args.get('other'))
            details = compare(json_data(path), json_data(other))
            text = encoded(details); label = 'comparison'; suffix = '.json'
        elif action == 'filter_json':
            text, details = filter_json(path, args.get('filter')); label = 'filtered'; suffix = '.jsonl'
        elif action == 'csv_to_xlsx':
            from .excel import workbook
            headers, rows = table_rows(path, args.get('delimiter'))
            text = workbook(headers, rows, MAX_OUTPUT_BYTES); label = 'spreadsheet'; suffix = '.xlsx'
            details = {'rows': len(rows), 'columns': len(headers), 'cell_types': 'text'}
        elif action == 'json_to_csv':
            text, details = json_to_csv(path); label = 'table'; suffix = '.csv'
        elif action == 'clean_csv':
            text, details = clean_csv(path, args); label = 'cleaned'; suffix = '.tsv' if (args.get('delimiter') or ('\t' if path.suffix.lower() == '.tsv' else ',')) == '\t' else '.csv'
        else:
            raise ValueError('Choose a listed data conversion, JSON format/compare/filter, or table action.')
        output = publish(path, label, suffix, text)
        note = ''
        if action == 'json_to_csv': note = ' JSON types became text; %d null or missing cells became empty.' % details['null_or_missing_cells_to_empty']
        elif action == 'csv_to_xlsx': note = ' Cell values remain text, including leading zeros and formula-like text.'
        elif action in ('yaml_to_json', 'json_to_yaml', 'toml_to_json', 'xml_to_json', 'json_to_xml'):
            note = ' Comments and original formatting are not preserved. ' + details.get('conversion', details.get('scalar_profile', 'Values use the JSON-compatible scalar profile.'))
        return {'status': 'completed', 'output': output, 'outputs': [output], 'details': details,
                'summary': 'Saved a new ' + label + ' copy beside ' + path.name + '. Originals were not changed.' + note}
    except (ValueError, TypeError, KeyError, OSError, csv.Error, sqlite3.Error, RecursionError, subprocess.SubprocessError) as error:
        return {'status': 'problem', 'problem': str(error)}
