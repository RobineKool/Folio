"""Historical protocol 2 import contracts; synthetic library replay under 0.4.

Current host execution is covered by the protocol 3 suites, not this module.
"""
import copy
from decimal import Decimal
from datetime import datetime, timezone
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from backend.adapters.cli import api_example
from backend.adapters.package import canonical, digest, build_package, read_json, AdapterError
from backend.adapters.protocol import ImportSet, parse_result
from backend.adapters.imports_v2 import Acquisition, bind
from backend.adapters.service import AdapterService
from backend.adapters.schema import ConnectionBody, Manifest
from backend.vault import Vault


@pytest.fixture(autouse=True)
def historical_protocol_context(monkeypatch):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', '0.4.0')


STAMP = '2026-01-01T00:00:00+00:00'


def candidate(scope='fund',symbol='BTC',quantity='2'):
    return {'scope':scope,'as_of':STAMP,'kind':'quantity','evidence':[scope],
        'holdings':[{'symbol':symbol,'name':symbol,'market':'crypto','category':'crypto','currency':'USD','quantity':quantity}]}


@pytest.fixture
def scope_service(tmp_path,monkeypatch):
    vault=Vault(tmp_path,test_key=b'V'*32)
    service=AdapterService(vault)
    manifest=read_json(api_example()['manifest.json'])
    manifest.update(protocol_version=2,scopes=['fund','spot'],operations=['fund','spot'])
    manifest=Manifest.model_validate(manifest).model_dump(mode='json')
    package={'manifest':manifest,'digest':'package1'}
    monkeypatch.setattr(service.registry,'load',lambda *a,**kw:package)
    monkeypatch.setattr(service.registry,'policy',lambda *a,**kw:{})
    vault.put('platform',manifest['id'],{'id':manifest['id'],'name':'Synthetic'})
    account_id=service.create_account(manifest['id'],'Synthetic')['id']
    account=vault.get('account',account_id);account['partitions']=['holdings','fund','spot'];vault.put('account',account_id,account)
    connection=service.configure(ConnectionBody(adapter_id=manifest['id'],account_id=account_id,kind='api',partition_map={'fund':'fund','spot':'spot'}))
    yield service,package,connection
    vault.db.close()


def acquisition():
    scopes={}
    for scope in ['fund','spot']:
        scopes[scope]={'operations':[scope],'complete':True,'empty_confirmed':False,
            'inventory':{('crypto','BTC'):Decimal('2')},'kind':'quantity','currency':'USD','response_digest':scope}
    return Acquisition({},'synthetic-uid','synthetic-mainnet',STAMP,{'id':'synthetic','version':'1.0.0'},scopes)


def bound(service,package,connection):
    return bind(service,connection,package,acquisition(),ImportSet.model_validate({'protocol_version':2,'batches':[candidate('fund'),candidate('spot')]}))


def test_quantity_protocol_rejects_invented_values_costs_float_and_unknown_fields():
    for patch in [{'value':'3'},{'cost':'3'},{'quantity':2.0},{'account_id':'other'}]:
        raw=candidate();raw['holdings'][0].update(patch)
        with pytest.raises(ValueError):parse_result({'protocol_version':2,'batches':[raw]},2)
    result=parse_result({'protocol_version':2,'batches':[candidate()]},2)
    assert parse_result(result.model_dump(mode='json'),2)==result


def test_quantity_set_commits_two_scopes_atomically_without_prices(scope_service):
    service,package,connection=scope_service
    preview=service.preview_parsed(bound(*scope_service))
    assert len(preview['batches'])==2
    result=service.commit(preview['preview_id'])
    assert len(result['results'])==2
    assert service.vault.get('adapter_connection',connection['id'])['verified']
    assert len(service.vault.all('current'))==2
    for snap in service.vault.all('snapshot'):
        assert snap['holdings'][0]['quantity']=='2'
        assert snap['holdings'][0]['value'] is None
        assert not snap['holdings'][0]['quote_approved']
        assert snap['summary']['acquisition']['complete']


def test_first_confirmation_records_success_and_schedule_edits_keep_history(scope_service):
    service, package, connection = scope_service
    service.commit(service.preview_parsed(bound(*scope_service))['preview_id'])
    job = service.vault.get('adapter_job', connection['id'])
    assert job['status'] == 'success' and job['last_success']
    current = service.vault.get('adapter_connection', connection['id'])
    body = {k: v for k, v in current.items() if k in ConnectionBody.model_fields}
    body.update(expected_revision=current['revision'], schedule={'mode': 'interval', 'minutes': 60})
    service.configure(ConnectionBody(**body), current['id'])
    saved = service.vault.get('adapter_job', connection['id'])
    assert saved['last_success'] == job['last_success'] and saved['status'] == 'success'
    assert saved['next_run']


def test_second_partition_failure_rolls_back_first_partition(scope_service,monkeypatch):
    service,package,connection=scope_service
    preview=service.preview_parsed(bound(*scope_service))
    original=service.save_parsed
    def fail(parsed,**kw):
        if 'snapshot' in parsed and parsed['snapshot'].partition_id=='spot':raise AdapterError('injected')
        return original(parsed,**kw)
    monkeypatch.setattr(service,'save_parsed',fail)
    with pytest.raises(AdapterError):service.commit(preview['preview_id'])
    assert service.vault.all('snapshot')==[]
    assert service.vault.all('adapter_document')==[]
    assert not service.vault.get('adapter_connection',connection['id'])['verified']


def test_parser_cannot_drop_rows_forge_evidence_or_expand_scope(scope_service):
    service,package,connection=scope_service
    for edit in [lambda b:b.update(evidence=['unrequested']),lambda b:b['holdings'][0].update(quantity='1'),lambda b:b.update(scope='unknown')]:
        batch=candidate('fund');edit(batch)
        with pytest.raises(AdapterError):bind(service,connection,package,acquisition(),ImportSet.model_validate({'protocol_version':2,'batches':[batch,candidate('spot')]}))


def test_stale_preview_and_wrong_subject_do_not_replace_any_scope(scope_service):
    service,package,connection=scope_service
    preview=service.preview_parsed(bound(*scope_service))
    service.commit(preview['preview_id'])
    connection=service.vault.get('adapter_connection',connection['id'])
    acquired=acquisition()
    changed=Acquisition(acquired.responses,'different-uid',acquired.service,acquired.acquired_at,acquired.policy,acquired.scopes)
    with pytest.raises(AdapterError):bind(service,connection,package,changed,ImportSet.model_validate({'protocol_version':2,'batches':[candidate('fund'),candidate('spot')]}))
    parsed=bound(service,package,connection)
    service.rename_account(connection['account_id'],'Renamed')
    with pytest.raises(AdapterError):service.save_parsed(parsed)
    assert len(service.vault.all('snapshot'))==2
