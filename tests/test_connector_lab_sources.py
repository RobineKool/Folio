"""Validate the independent source contracts, not the connector runtime."""
from contextlib import contextmanager
import json
import threading
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError

import pytest

from tests.fixtures.connector_lab.source_server import DEFAULT,handler


@pytest.fixture
def source(tmp_path):
    state=tmp_path/'state.json';state.write_text(json.dumps(DEFAULT),encoding='utf-8')
    server=ThreadingHTTPServer(('127.0.0.1',0),handler(state));thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    def get(path,*,key=True,method='GET'):
        request=Request(f'http://127.0.0.1:{server.server_port}'+path,method=method,
            headers={'X-Readonly-Key':'SYNTHETIC-API-KEY'} if key else {})
        try:
            with urlopen(request,timeout=5) as response:return response.status,response.read(),response.headers
        except HTTPError as exc:return exc.code,exc.read(),exc.headers
    def change(**values):state.write_text(json.dumps({**DEFAULT,**values}),encoding='utf-8')
    try:yield get,change
    finally:server.shutdown();server.server_close();thread.join(timeout=5);assert not thread.is_alive()


def test_readonly_origin_has_no_write_configuration_or_file_routes(source):
    get,_=source
    assert json.loads(get('/health',key=False)[1])==dict(source='synthetic-only',schema=1)
    assert get('/v1/identity',key=False)[0]==401
    for path in ('/../state.json','/state.json','/admin','/api/config','/docs'):assert get(path)[0]==404
    for method in ('POST','PUT','PATCH','DELETE'):assert get('/v1/holdings',method=method)[0]==405


def test_api_v1_is_stable_and_has_complete_one_based_two_row_pages(source):
    get,_=source
    before=json.loads(get('/v1/identity')[1]);assert before==dict(success=True,accountId='SYNTHETIC-API-ACCOUNT-001',readOnly=True)
    pages=[json.loads(get(f'/v1/holdings?page={p}&limit=2')[1]) for p in (1,2)]
    assert [p['page'] for p in pages]==[1,2] and all(p['total']==3 for p in pages)
    assert [r['quantity'] for p in pages for r in p['items']]==['1.2300','2','0.50']
    assert json.loads(get('/v1/identity')[1])==before


def test_api_v2_changes_schema_and_pagination_while_old_paths_fail(source):
    get,change=source;change(api='v2')
    assert get('/v1/identity')[0]==410 and get('/v1/holdings?page=1&limit=2')[0]==410
    assert json.loads(get('/v2/session')[1])==dict(ok=True,owner='SYNTHETIC-API-ACCOUNT-001',readonly=True)
    pages=[json.loads(get(f'/v2/inventory?index={p}&batch=1')[1]) for p in (0,1,2)]
    assert [p['index'] for p in pages]==[0,1,2] and all(p['count']==3 for p in pages)
    assert [r['units'] for p in pages for r in p['positions']]==['1.2300','2','0.50']


@pytest.mark.parametrize('query',['page=-1&limit=2','page=5&limit=2','page=1&limit=1','page=1&page=2&limit=2','page=1&limit=2&account=other'])
def test_source_rejects_queries_outside_its_declared_pagination_contract(source,query):
    get,_=source;assert get('/v1/holdings?'+query)[0]==400


def test_web_schema_change_has_new_selectors_and_preserves_exact_totals(source):
    get,change=source
    v1=get('/assets',key=False);assert v1[0]==200 and v1[2].get_content_type()=='text/html'
    assert b'id="identity"' in v1[1] and b'class="value">100.10' in v1[1]
    change(web='v2');v2=get('/assets',key=False)[1]
    assert b'id="holder"' in v2 and b'class="amount">100.10' in v2 and b'id="identity"' not in v2
    assert b'125.30' in v1[1] and b'125.30' in v2


def test_explicit_empty_and_incomplete_sources_remain_distinct(source):
    get,change=source
    change(api_fault='short',web_fault='short')
    p=json.loads(get('/v1/holdings?page=1&limit=2')[1]);assert p['total']==3 and len(p['items'])==1
    html=get('/assets',key=False)[1];assert html.count(b'class="row"')==1 and b'class="count">2' in html
    change(api_fault='empty',web_fault='empty')
    p=json.loads(get('/v1/holdings?page=1&limit=2')[1]);assert p['total']==0 and not p['items']
    html=get('/assets',key=False)[1];assert b'EMPTY' in html and b'class="count">0' in html and b'0.00' in html
