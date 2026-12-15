"""Exercise browser transfers with a disposable loopback server and fictional files."""
import http.client
import json
import threading
from urllib.parse import quote

import pytest

from convert_flower import web


@pytest.fixture
def request_local(tmp_path, monkeypatch):
    monkeypatch.setattr(web, 'WORK', tmp_path)
    server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.Flower)
    worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
    worker.start()

    def send(method, url, body=None, headers=None):
        connection = http.client.HTTPConnection(*server.server_address, timeout=5)
        try:
            connection.request(method, url, body, headers or {})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    yield send
    server.shutdown()
    server.server_close()
    worker.join()


@pytest.mark.parametrize('stem', ['Mélodie été', '音楽', 'session' * 17])
def test_download_retains_audio_extension_and_contents(request_local, monkeypatch, stem):
    name = stem + '.opus'
    status, _, data = request_local('POST', '/api/upload', b'OggS', {'X-Filename': quote(name)})
    assert status == 200
    item = json.loads(data)
    assert item['name'].endswith('.opus')
    assert 'audio' in [petal['id'] for petal in item['petals']]

    def convert(petal, action, source, options):
        source.with_name(source.stem + ' converted.wav').write_bytes(b'finished')
        return {'status': 'completed'}

    monkeypatch.setattr(web.petals, 'run', convert)
    body = dict(token=item['token'], name=item['name'], petal='audio', action='convert')
    status, _, result = request_local('POST', '/api/run', json.dumps(body))
    assert status == 200
    output, = json.loads(result)['files']
    status, headers, content = request_local('GET', output['url'])
    assert status == 200 and content == b'finished'
    assert "filename*=UTF-8''" + quote(output['name']) in headers['Content-Disposition']


def test_overlapping_actions_cannot_mix_download_lists(request_local, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    _, _, data = request_local('POST', '/api/upload', b'example', {'X-Filename': 'take.wav'})
    item = json.loads(data)
    started, release = threading.Event(), threading.Event()

    def convert(petal, action, source, options):
        if action == 'first':
            started.set()
            assert release.wait(5)
        source.with_name(action + '.wav').write_bytes(b'finished')
        return {'status': 'completed'}

    def submit(action):
        body = dict(token=item['token'], name=item['name'], petal='audio', action=action)
        return request_local('POST', '/api/run', json.dumps(body))

    monkeypatch.setattr(web.petals, 'run', convert)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(submit, 'first')
        try:
            assert started.wait(3)
            status, _, result = submit('second')
            assert status == 409 and json.loads(result)['status'] == 'problem'
        finally:
            release.set()
        assert [f['name'] for f in json.loads(pending.result()[2])['files']] == ['first.wav']
    assert [f['name'] for f in json.loads(submit('second')[2])['files']] == ['second.wav']


@pytest.mark.parametrize('extension,delimiter', [('csv', ','), ('tsv', '\t')])
@pytest.mark.parametrize('break_text', ['\r', '\r\n', '\n'])
def test_spreadsheet_download_preserves_cells(request_local, extension, delimiter, break_text):
    """Check the real downloaded workbook, including the text an XML reader sees."""
    import csv
    import io
    from xml.etree import ElementTree
    from zipfile import ZipFile

    rows = [
        ['account', 'pickup' + break_text + 'note', 'reference'],
        ['00017', ' Étage 2' + break_text + 'A & B <north> ', '=1+2'],
        ['00018', 'Desk "C", west', ''],
        ['00019', 'Literal &#13; stays text', 'A-42'],
    ]
    stream = io.StringIO(newline='')
    csv.writer(stream, delimiter=delimiter).writerows(rows)
    source = stream.getvalue().encode('utf-8-sig')
    status, _, raw = request_local('POST', '/api/upload', source, {'X-Filename': 'orders.' + extension})
    assert status == 200
    item = json.loads(raw)
    body = dict(token=item['token'], name=item['name'], petal='data', action='csv_to_xlsx')
    status, _, result = request_local('POST', '/api/run', json.dumps(body))
    assert status == 200, result
    output, = json.loads(result)['files']
    assert output['name'].endswith('.xlsx')
    status, _, content = request_local('GET', output['url'])
    assert status == 200
    with ZipFile(io.BytesIO(content)) as workbook:
        sheet = ElementTree.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
    ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    assert sheet.find('.//s:f', ns) is None
    actual = []
    for row in sheet.findall('s:sheetData/s:row', ns):
        cells = row.findall('s:c', ns)
        assert all(cell.get('t') == 'inlineStr' for cell in cells)
        actual.append([cell.find('s:is/s:t', ns).text or '' for cell in cells])
    assert actual == rows


def test_json_download_keeps_distinct_decimal_values(request_local):
    import csv
    import io

    # Keep literal JSON tokens here. A float fixture would round before upload.
    source = (b'[{"id":"001","reading":9007199254740992.0,"offset":-0,"active":true},'
              b'{"id":"002","reading":9007199254740993.0,"offset":1e-400,"active":false},'
              b'{"id":"003","reading":0.10000000000000001,"offset":-2.500E+02,"active":null},'
              b'{"id":"004","reading":12.30,"offset":"001.50"}]')
    status, _, raw = request_local('POST', '/api/upload', source, {'X-Filename': 'readings.json'})
    assert status == 200
    item = json.loads(raw)
    body = dict(token=item['token'], name=item['name'], petal='data', action='json_to_csv')
    status, _, result = request_local('POST', '/api/run', json.dumps(body))
    assert status == 200
    output, = json.loads(result)['files']
    status, _, content = request_local('GET', output['url'])
    assert status == 200
    assert list(csv.reader(io.StringIO(content.decode('utf-8'), newline=''))) == [
        ['id', 'reading', 'offset', 'active'],
        ['001', '9007199254740992.0', '-0', 'true'],
        ['002', '9007199254740993.0', '1e-400', 'false'],
        ['003', '0.10000000000000001', '-2.500E+02', ''],
        ['004', '12.30', '001.50', ''],
    ]
