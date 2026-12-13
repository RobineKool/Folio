"""Ordinary local password saves are separate from granting source access."""
import copy

import pytest
from fastapi.testclient import TestClient

from backend.adapters.package import canonical
from backend.app import create_app
from backend.connector_v3.errors import ConnectorError
from backend.models import Schedule
from tests.test_connector_v3_service import setup,statement,connection_body
from tests.test_connector_v3_mail import configure_mail,fake_transport


@pytest.mark.parametrize('method',['file','mail'])
def test_password_save_creates_local_draft_and_reading_still_requires_confirmation(setup,monkeypatch,method):
    service,first,_,_=setup
    configure_mail(service,first);fake_transport(monkeypatch)
    shared=copy.deepcopy(service.vault.get('secret','mail'))
    other=service.create_account(service.connection(first)['adapter_id'],'New synthetic password account')['id']
    body=connection_body(service,first,account_id=other,method=method)
    saved=service.save_pdf_password(body,'SYNTHETIC-PDF-PASSWORD')
    c=service.connection(saved['id'])
    assert c['grant'] is None and not c['verified'] and c['schedule']['mode']=='off'
    public={value['id']:value for value in service.connections()}
    assert public[saved['id']]['credentials']['pdf_password'] is True
    assert public[first]['credentials']['pdf_password'] is False
    assert 'SYNTHETIC-PDF-PASSWORD' not in str(service.connections())
    assert service.vault.get('secret','mail')==shared
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.preview(c['id'],data=canonical(statement()) if method=='file' else None)
    assert not service.vault.all('snapshot') and not service.vault.all('import_run')
    assert not service.vault.all('connector_job')
    service.configure(body.model_copy(update={'expected_revision':saved['revision']}),c['id'])
    assert service.connection(c['id'])['grant']
    result=service.preview(c['id'],data=canonical(statement()) if method=='file' else None)
    service.commit(result['preview_id'])
    assert len(service.vault.all('snapshot'))==1


def test_password_save_pauses_existing_connection_and_preserves_portfolio(setup,monkeypatch):
    service,key,_,_=setup
    configure_mail(service,key);fake_transport(monkeypatch)
    service.commit(service.preview(key)['preview_id'])
    service.schedule(key,Schedule(mode='interval',minutes=30),service.connection(key)['revision'])
    records={kind:copy.deepcopy(service.vault.all(kind)) for kind in ('snapshot','current','import_run')}
    c=service.connection(key)
    saved=service.save_pdf_password(connection_body(service,key,expected_revision=c['revision']),'SYNTHETIC-NEW-PASSWORD',key)
    c=service.connection(key)
    assert saved['revision']==c['revision'] and not c['grant'] and not c['verified']
    assert c['schedule']['mode']=='off' and c['pending_schedule']['mode']=='interval'
    assert all(service.vault.all(kind)==value for kind,value in records.items())
    service.configure(connection_body(service,key,expected_revision=c['revision']),key)
    assert service.connection(key)['schedule']['mode']=='off'


def test_failed_local_password_save_does_not_leave_a_partial_connection(setup,monkeypatch):
    service,key,_,_=setup
    other=service.create_account(service.connection(key)['adapter_id'],'Synthetic failed save')['id']
    before={kind:copy.deepcopy(service.vault.all(kind)) for kind in ('account','connector_connection','secret')}
    def unavailable(*args,**kwargs):raise RuntimeError('Synthetic local write failed')
    monkeypatch.setattr(service,'credentials',unavailable)
    with pytest.raises(RuntimeError,match='Synthetic local write failed'):
        service.save_pdf_password(connection_body(service,key,account_id=other),'SYNTHETIC-PASSWORD')
    assert all(service.vault.all(kind)==value for kind,value in before.items())


def test_password_save_http_routes_return_metadata_and_no_source_authorization(setup):
    service,key,_,_=setup
    other=service.create_account(service.connection(key)['adapter_id'],'Synthetic HTTP password')['id']
    body=connection_body(service,key,account_id=other).model_dump()
    with TestClient(create_app(service.vault,run_scheduler=False,connectors_v3=True)) as client:
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        value={'configuration':body,'pdf_password':'SYNTHETIC-HTTP-PASSWORD'}
        result=client.post('/api/connectors/connections/pdf-password',json=value)
        assert result.status_code==200,result.text
        saved=result.json();assert set(saved)=={'id','revision'}
        body['expected_revision']=saved['revision']
        result=client.post('/api/connectors/connections/'+saved['id']+'/pdf-password',json=value)
        assert result.status_code==200,result.text
        public=next(c for c in client.get('/api/connectors/connections').json() if c['id']==saved['id'])
        assert public['authorized'] is False and public['credentials']['pdf_password'] is True
        assert 'SYNTHETIC-HTTP-PASSWORD' not in str(public) and not service.vault.all('snapshot')
