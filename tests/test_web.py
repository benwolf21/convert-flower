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
