import asyncio
import hashlib
import io
import json
from pathlib import Path

import httpx
import pytest
import starlette.formparsers
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.testclient import TestClient

from backend import app as app_module
from backend import uploads
from backend.app import create_app
from backend.vault import Vault


def probe_app(path='/upload'):
    app = FastAPI()
    app.router.route_class = uploads.MemoryUploadRoute
    app.add_middleware(uploads.RequestBodyLimit)

    @app.post(path)
    async def upload(file: UploadFile = File(...), password: str = Form('')):
        data = await file.read()
        return {'size': len(data), 'digest': hashlib.sha256(data).hexdigest()}

    @app.post('/body')
    async def body(value: dict):
        return {'ok': True}

    return app


def multipart(data, *, ending=True):
    result = b'--test-boundary\r\nContent-Disposition: form-data; name="file"; filename="synthetic.bin"\r\n\r\n' + data
    return result + (b'\r\n--test-boundary--\r\n' if ending else b'')


MULTIPART = (b'content-type', b'multipart/form-data; boundary=test-boundary')


async def streamed_request(app, chunks, *, path='/upload', headers=(), disconnect=False):
    """Deliver separate ASGI chunks; TestClient otherwise coalesces generators."""
    consumed = 0
    messages = []
    finished = asyncio.Event()

    async def receive():
        nonlocal consumed
        if consumed < len(chunks):
            chunk = chunks[consumed]
            consumed += 1
            return {'type': 'http.request', 'body': chunk, 'more_body': consumed < len(chunks) or disconnect}
        if not disconnect:
            await finished.wait()
        return {'type': 'http.disconnect'}

    async def send(message):
        messages.append(message)
        if message['type'] == 'http.response.body' and not message.get('more_body', False):
            finished.set()

    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
             'scheme': 'http', 'path': path, 'raw_path': path.encode(), 'query_string': b'',
             'root_path': '', 'headers': [(b'host', b'testserver'), *headers],
             'client': ('127.0.0.1', 12345), 'server': ('testserver', 80)}
    await app(scope, receive, send)
    status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
    body = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    return status, body, consumed


@pytest.fixture
def memory_files(monkeypatch):
    files = []
    original = uploads._MemoryFile

    class TrackedMemory(original):
        def __init__(self):
            super().__init__()
            files.append(self)

    def forbidden_temp(*args, **kwargs):
        pytest.fail('HTTP uploads must never create a spooled temporary file')

    monkeypatch.setattr(uploads, '_MemoryFile', TrackedMemory)
    monkeypatch.setattr(starlette.formparsers, 'SpooledTemporaryFile', forbidden_temp)
    return files


@pytest.mark.parametrize('path,limit', uploads.FILE_LIMITS.items())
def test_file_limit_accepts_boundary_and_rejects_one_byte_over(path, limit, memory_files):
    data = b'x' * limit
    with TestClient(probe_app(path)) as client:
        response = client.post(path, files={'file': ('synthetic.bin', data)})
        assert response.status_code == 200, response.text
        assert response.json() == {'size': limit, 'digest': hashlib.sha256(data).hexdigest()}
        response = client.post(path, files={'file': ('synthetic.bin', data + b'x')})
        assert response.status_code == 413
    assert memory_files and all(file.closed for file in memory_files)


def test_large_upload_stays_in_memory_and_releases_on_success(memory_files):
    data = b'SYNTHETIC_PRIVATE_MARKER\n' * 60000
    assert len(data) > uploads.MIB
    with TestClient(probe_app()) as client:
        response = client.post('/upload', files={'file': ('synthetic.bin', data)}, data={'password': 'SYNTHETIC_PASSWORD'})
        assert response.status_code == 200
        assert response.json()['digest'] == hashlib.sha256(data).hexdigest()
        assert 'SYNTHETIC' not in response.text
    assert len(memory_files) == 1 and memory_files[0].closed
    # The file class has no disk-backed fallback, including calls to fileno().
    with uploads._MemoryFile() as file:
        with pytest.raises(io.UnsupportedOperation):
            file.fileno()


def test_chunked_body_stops_at_actual_limit(monkeypatch):
    monkeypatch.setattr(uploads, 'DEFAULT_BODY_LIMIT', 100)
    chunks = [b'{"value":"', b'x' * 60, b'x' * 60, b'x' * 60, b'"}']
    status, _, consumed = asyncio.run(streamed_request(probe_app(), chunks, path='/body',
        headers=[(b'content-type', b'application/json'), (b'transfer-encoding', b'chunked')]))
    assert status == 413 and consumed == 3


def test_chunked_multipart_stops_and_closes_partial_file(monkeypatch, memory_files):
    monkeypatch.setattr(uploads, 'DEFAULT_BODY_LIMIT', 1000)
    chunks = [multipart(b'x' * 200, ending=False), b'x' * 800, b'NEVER_READ']
    status, body, consumed = asyncio.run(streamed_request(probe_app(), chunks, headers=[MULTIPART]))
    assert status == 413 and consumed == 2
    assert b'NEVER_READ' not in body
    assert memory_files and all(file.closed for file in memory_files)


def test_chunked_upload_within_limits_keeps_exact_bytes(memory_files):
    data = bytes(range(256)) * 5000
    encoded = multipart(data)
    chunks = [encoded[n:n + 8192] for n in range(0, len(encoded), 8192)]
    status, body, consumed = asyncio.run(streamed_request(probe_app(), chunks, headers=[MULTIPART]))
    assert status == 200 and consumed == len(chunks)
    assert json.loads(body) == {'size': len(data), 'digest': hashlib.sha256(data).hexdigest()}
    assert memory_files and all(file.closed for file in memory_files)


@pytest.mark.parametrize('lengths', [[b'-1'], [b'not-a-size'], [b'1.0'], [b'9' * 100], [b'1', b'1']])
def test_invalid_lengths_are_400_without_reading_body(lengths):
    status, _, consumed = asyncio.run(streamed_request(probe_app(), [b'PRIVATE'],
        headers=[(b'content-length', value) for value in lengths]))
    assert status == 400 and consumed == 0


def test_declared_oversize_rejected_before_reading():
    status, _, consumed = asyncio.run(streamed_request(probe_app(), [b'PRIVATE'],
        headers=[(b'content-length', str(uploads.DEFAULT_BODY_LIMIT + 1).encode())]))
    assert status == 413 and consumed == 0


@pytest.mark.parametrize('length', [1, 100])
def test_false_content_length_is_rejected(length):
    status, _, _ = asyncio.run(streamed_request(probe_app(), [b'{"value":1}'], path='/body',
        headers=[(b'content-type', b'application/json'), (b'content-length', str(length).encode())]))
    assert status == 400


def test_conflicting_length_and_transfer_encoding_is_rejected():
    status, _, consumed = asyncio.run(streamed_request(probe_app(), [b'PRIVATE'],
        headers=[(b'content-length', b'7'), (b'transfer-encoding', b'chunked')]))
    assert status == 400 and consumed == 0


@pytest.mark.parametrize('failure', ['truncated', 'disconnect', 'missing_field', 'extra_file', 'large_field', 'many_fields'])
def test_failed_form_closes_memory_files(failure, memory_files):
    app = probe_app()
    if failure in ('truncated', 'disconnect'):
        status, _, _ = asyncio.run(streamed_request(app, [multipart(b'x' * 1024, ending=False)],
            headers=[MULTIPART], disconnect=failure == 'disconnect'))
        assert status == 400
    else:
        files = [('file', ('synthetic.bin', b'PRIVATE'))]
        data = {}
        expected = 413
        if failure == 'missing_field':
            files = [('wrong_name', ('synthetic.bin', b'PRIVATE'))]
            expected = 422
        elif failure == 'extra_file':
            files.append(('file', ('second.bin', b'PRIVATE')))
        elif failure == 'large_field':
            files.append(('password', (None, 's' * (uploads.MAX_FIELD_SIZE + 1))))
        else:
            files.extend((f'field{i}', (None, 's')) for i in range(uploads.MAX_FIELDS + 1))
        with TestClient(app) as client:
            response = client.post('/upload', files=files, data=data)
            assert response.status_code == expected
    assert memory_files and all(file.closed for file in memory_files)


def test_slow_upload_times_out_and_releases_memory(monkeypatch, memory_files):
    monkeypatch.setattr(uploads, 'UPLOAD_TIMEOUT', 0.05)

    async def run():
        async def content():
            yield multipart(b'x', ending=False)
            await asyncio.Event().wait()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=probe_app()), base_url='http://testserver') as client:
            result = await client.post('/upload', content=content(), headers=dict((k.decode(), v.decode()) for k, v in [MULTIPART]))
            assert result.status_code == 408
            result = await client.post('/upload', files={'file': ('synthetic.bin', b'ok')})
            assert result.status_code == 200

    asyncio.run(run())
    assert memory_files and all(file.closed for file in memory_files)


def test_concurrent_uploads_are_bounded_and_slots_recover(memory_files):
    async def run():
        app = probe_app()
        release = asyncio.Event()
        entered = asyncio.Queue()

        @app.post('/hold')
        async def hold(file: UploadFile = File(...)):
            await entered.put(True)
            await release.wait()
            return {'ok': True}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
            tasks = [asyncio.create_task(client.post('/hold', files={'file': ('synthetic.bin', b'x')})) for _ in range(2)]
            try:
                for _ in range(2):
                    await asyncio.wait_for(entered.get(), 2)
                denied = await client.post('/hold', files={'file': ('synthetic.bin', b'x')})
                assert denied.status_code == 429
            finally:
                release.set()
                results = await asyncio.gather(*tasks)
            assert all(result.status_code == 200 for result in results)
            assert (await client.post('/hold', files={'file': ('synthetic.bin', b'x')})).status_code == 200

    asyncio.run(run())
    assert len(memory_files) == 3 and all(file.closed for file in memory_files)


def test_cancelled_upload_releases_memory_and_concurrency_slot(monkeypatch, memory_files):
    monkeypatch.setattr(uploads, 'MAX_ACTIVE_UPLOADS', 1)

    async def run():
        started = asyncio.Event()

        async def content():
            yield multipart(b'x', ending=False)
            started.set()
            await asyncio.Event().wait()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=probe_app()), base_url='http://testserver') as client:
            task = asyncio.create_task(client.post('/upload', content=content(),
                headers=dict((k.decode(), v.decode()) for k, v in [MULTIPART])))
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert (await client.post('/upload', files={'file': ('synthetic.bin', b'ok')})).status_code == 200

    asyncio.run(run())
    assert len(memory_files) == 2 and all(file.closed for file in memory_files)


def test_real_app_auth_precedes_body_read_and_adapter_route_uses_memory(tmp_path, monkeypatch, memory_files):
    from tests.test_connector_v3 import signed

    app = create_app(Vault(tmp_path / 'db', test_key=b'k' * 32), run_scheduler=False)
    status, _, consumed = asyncio.run(streamed_request(app, [multipart(b'PRIVATE')],
        path='/api/import/csv', headers=[MULTIPART]))
    assert status == 401 and consumed == 0 and not memory_files
    monkeypatch.setattr(app.state.engine.connectors, 'inspect', lambda data: {'size': len(data)})
    with TestClient(app) as client:
        headers = {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        # The route verifies the signed protocol declaration before dispatch.
        # Large in-memory success is covered by the independent upload test.
        data = signed().raw
        result = client.post('/api/adapters/inspect', files={'file': ('synthetic.bin', data)}, headers=headers)
        assert result.status_code == 200 and result.json()['size'] == len(data)
        result = client.post('/api/import/csv', files={'file': ('synthetic.csv', b'x' * (2 * uploads.MIB + 1))}, headers=headers)
        assert result.status_code == 413
        stream_headers = [MULTIPART, (b'x-folio-token', headers['X-Folio-Token'].encode()),
                          (b'cookie', ('folio_session=' + client.cookies['folio_session']).encode())]
        status, _, consumed = asyncio.run(streamed_request(app,
            [multipart(b'x' * uploads.MIB, ending=False), b'x' * uploads.MIB, b'x' * uploads.MIB, b'NEVER_READ'],
            path='/api/import/csv', headers=stream_headers))
        assert status == 413 and consumed == 3
    assert memory_files and all(file.closed for file in memory_files)


def test_guide_works_with_only_public_document(tmp_path, monkeypatch):
    clean_root = tmp_path / 'source'
    docs = clean_root / 'docs'
    docs.mkdir(parents=True)
    public_guide = Path(app_module.ROOT) / 'docs/outlook-setup.md'
    (docs / public_guide.name).write_bytes(public_guide.read_bytes())
    monkeypatch.setattr(app_module, 'ROOT', clean_root)
    with TestClient(create_app(Vault(tmp_path / 'db', test_key=b'k' * 32), run_scheduler=False)) as client:
        assert client.get('/api/microsoft/guide').status_code == 401
        client.get('/api/bootstrap')
        response = client.get('/api/microsoft/guide')
        assert response.status_code == 200
        assert response.text == public_guide.read_text(encoding='utf-8')
        assert 'text/plain' in response.headers['content-type']
        assert response.headers['cache-control'] == 'no-store'
