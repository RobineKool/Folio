"""Mailbox reads use fake transports and synthetic statements, never a live login."""
import base64
import copy
import threading
import time
from email.message import EmailMessage

import pytest

from backend.adapters.package import canonical,digest,read_json
from backend.connector_v3 import mailbox
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.mailbox import MailboxBroker,collect
from backend.connector_v3.schema import Operation
from backend.connector_v3.service import ConnectionBody
from backend.models import Schedule
from backend.mail_connection import save as save_mailbox, destination
from tests.test_connector_v3_service import setup,statement


def configure_mail(service,connection):
    profile=save_mailbox(service.vault,{'username':'synthetic@example.test','host':'imap.163.com','mail_provider':'imap'})
    service.vault.put('secret','mail',{'mail_target':destination(profile),'auth_code':'SYNTHETIC-AUTH-NOT-A-REAL-SECRET'})
    c=service.connection(connection);p=service.vault.get('connector_package',c['adapter_id'])
    return service.configure(ConnectionBody(adapter_id=c['adapter_id'],account_id=c['account_id'],method='mail',
        scopes=['holdings'],accepted_digest=p['active'],accepted_permissions=p['permissions'],expected_revision=c['revision']),connection)


def test_shared_mail_auth_and_separate_connection_pdf_password_status(setup):
    service,first,_,_=setup
    configure_mail(service,first)
    c=service.connection(first);p=service.vault.get('connector_package',c['adapter_id'])
    account=service.create_account(c['adapter_id'],'Second synthetic statement account')['id']
    second=service.configure(ConnectionBody(adapter_id=c['adapter_id'],account_id=account,method='mail',
        scopes=['holdings'],accepted_digest=p['active'],accepted_permissions=p['permissions']))['id']
    service.credentials(first,{'pdf_password':'SYNTHETIC-FIRST-PDF'})
    original=copy.deepcopy(service.connection(first))
    flags={v['id']:v['credentials']['pdf_password'] for v in service.connections()}
    assert flags[first] is True and flags[second] is False
    service.credentials(second,{'pdf_password':'SYNTHETIC-SECOND-PDF'})
    assert service.connection(first)==original
    assert service.vault.get('secret','connector:'+first)['pdf_password']=='SYNTHETIC-FIRST-PDF'
    assert service.vault.get('secret','connector:'+second)['pdf_password']=='SYNTHETIC-SECOND-PDF'
    assert service.vault.get('secret','mail')['auth_code']=='SYNTHETIC-AUTH-NOT-A-REAL-SECRET'
    public=service.connections()
    assert all(v['credentials']['pdf_password'] is True for v in public)
    assert 'SYNTHETIC-FIRST-PDF' not in str(public) and 'SYNTHETIC-SECOND-PDF' not in str(public)
    assert not service.vault.all('snapshot')


def fake_transport(monkeypatch):
    real=mailbox.execute
    def execute(kind,payload,**limits):
        if kind!='mail':return real(kind,payload,**limits)
        assert payload['credentials']['auth_code']=='SYNTHETIC-AUTH-NOT-A-REAL-SECRET'
        data=canonical(statement())
        return {'attachments':[{'data':base64.b64encode(data).decode(),'source_hash':digest(data)}]}
    monkeypatch.setattr(mailbox,'execute',execute)


def test_real_wasm_mail_preview_schedule_and_background_commit(setup,monkeypatch):
    service,connection,_,_=setup
    configure_mail(service,connection);fake_transport(monkeypatch)
    p=service.preview(connection);service.commit(p['preview_id'])
    c=service.connection(connection)
    service.schedule(connection,Schedule(mode='interval',minutes=1),c['revision'])
    from datetime import datetime,timezone
    due=datetime.fromisoformat(service.vault.get('connector_job',connection)['next_run'])
    assert 0 < (due-datetime.now(timezone.utc)).total_seconds() <= 60
    assert service.connection(connection)['schedule']['minutes']==1
    service.scheduled_run(connection)
    assert service.vault.get('connector_job',connection)['status']=='success'
    assert len(service.vault.all('snapshot'))==1
    assert 'mail_profile' not in service.connections()[0]
    assert 'SYNTHETIC-AUTH' not in str(service.vault.all('import_run'))
    assert service.vault.all('import_run')[-1]['adapter']['protocol']==3


@pytest.mark.parametrize('catch_up,missed_before_start,dispatch',[(False,True,False),(True,True,True),(False,False,True)])
def test_scheduler_respects_restart_catch_up(setup,monkeypatch,catch_up,missed_before_start,dispatch):
    from datetime import datetime,timedelta,timezone
    from types import SimpleNamespace
    service,key,_,_=setup
    configure_mail(service,key)
    c=service.connection(key)
    assert c['method']==c['kind']=='mail'
    c.update(verified=True,schedule=Schedule(mode='interval',catch_up=catch_up).model_dump())
    service.vault.put('connector_connection',key,c)
    before=datetime.now(timezone.utc)-timedelta(minutes=1)
    service.started_at=before+timedelta(seconds=30 if missed_before_start else -30)
    service.vault.put('connector_job',key,{'next_run':before.isoformat()})
    calls=[]
    monkeypatch.setattr('backend.connector_v3.service.threading.Thread',lambda **kw:SimpleNamespace(start=lambda:calls.append(kw)))
    service.tick();service.tick()
    assert bool(calls)==dispatch
    assert len(calls)<=1
    assert datetime.fromisoformat(service.vault.get('connector_job',key)['next_run'])>datetime.now(timezone.utc)


def test_scheduler_does_not_dispatch_when_kind_no_longer_matches_signed_task(setup,monkeypatch):
    service,key,_,_=setup
    c=service.connection(key)
    assert c['kind']=='file'
    c.update(kind='mail',verified=True,schedule=Schedule(mode='interval').model_dump())
    service.vault.put('connector_connection',key,c)
    service.vault.put('connector_job',key,{'next_run':'2025-01-01T00:00:00+00:00'})
    monkeypatch.setattr('backend.connector_v3.service.threading.Thread',
                        lambda **kw:pytest.fail('Mismatched task dispatched'))
    service.tick()
    assert service.connections()[0]['task_removed']


@pytest.mark.parametrize('change',['disconnect','profile','password'])
def test_mail_changes_invalidate_preview(setup,monkeypatch,change):
    service,connection,_,_=setup
    configure_mail(service,connection);fake_transport(monkeypatch)
    p=service.preview(connection)
    if change=='disconnect':service.vault.delete('secret','mail')
    elif change=='profile':save_mailbox(service.vault,{'username':'different@example.test','host':'imap.163.com'})
    else:service.credentials(connection,{'pdf_password':'SYNTHETIC-PASSWORD'})
    with pytest.raises(ConnectorError,match='CONNECTOR_CONFLICT'):service.commit(p['preview_id'])
    assert not service.vault.all('snapshot')


def test_attachment_handle_is_run_local_and_auth_is_never_returned(setup,monkeypatch):
    service,connection,_,files=setup
    configure_mail(service,connection);fake_transport(monkeypatch)
    manifest=read_json(files['manifest.json']);ops={k:Operation.model_validate(v) for k,v in manifest['operations'].items()}
    first=MailboxBroker(service.vault);second=MailboxBroker(service.vault)
    args={'deadline':time.monotonic()+30,'cancel':threading.Event()}
    observed=first.execute(ops['mailbox'],{},**args)
    assert 'credentials' not in str(observed.data) and 'AUTH' not in str(observed.data)
    handle=observed.data['items'][0]['handle']
    with pytest.raises(ConnectorError,match='CONNECTOR_AUTHORIZATION'):second.execute(ops['attachment'],{'handle':handle},**args)
    first.close();assert first.handles=={}


def test_imap_peek_readonly_and_filter_before_body(monkeypatch):
    calls=[]
    msg=EmailMessage();msg['From']='statements@broker.example';msg['Subject']='Synthetic statement';msg['Date']='Thu, 01 Jan 2026 00:00:00 +0000'
    msg.set_content('synthetic');msg.add_attachment(canonical(statement()),maintype='application',subtype='json',filename='synthetic.json')
    raw=msg.as_bytes()
    class Fake:
        def __init__(self,*a,**kw):calls.append(('connect',a,kw))
        def login(self,*a):calls.append(('login',))
        def select(self,*a,**kw):calls.append(('select',a,kw));return 'OK',[]
        def uid(self,action,*a):
            calls.append((action,a))
            if action=='search':
                assert 'FROM' not in a  # 163 can miss encoded forwarded From.
                return 'OK',[b'1 2']
            if 'HEADER' in a[-1]:
                header=raw if a[0]==b'1' else b'From: unrelated@example.test\r\nSubject: Synthetic statement\r\n\r\n'
                return 'OK',[(b'1 (RFC822.SIZE '+str(len(raw)).encode()+b')',header)]
            assert a[0]==b'1';return 'OK',[(b'1',raw)]
        def logout(self):calls.append(('logout',))
    monkeypatch.setattr(mailbox.imaplib,'IMAP4_SSL',Fake)
    monkeypatch.setattr('backend.connector_v3.mailbox.identify_mail_client',lambda _:None)
    result=collect({'host':'imap.163.com','username':'synthetic@example.test'},{'auth_code':'synthetic','mail_target':['imap','synthetic@example.test','imap.163.com',993,'tls','']},
        {'sender':'statements@broker.example','subject':'Synthetic statement','suffix':'.json'})
    assert len(result['attachments'])==1
    assert next(c for c in calls if c[0]=='select')[2]['readonly'] is True
    assert all('PEEK' in c[1][-1] for c in calls if c[0]=='fetch')
    assert calls[-1]==('logout',)


def test_forwarded_encoded_sender_is_decoded_before_download(monkeypatch):
    from email.header import Header
    msg=EmailMessage();msg['Subject']='日结单';msg.set_content('synthetic')
    msg.add_attachment(b'SYNTHETIC-PDF',maintype='application',subtype='pdf',filename='daily.pdf')
    raw=('From: '+Header('Broker <statements@broker.example>','utf-8').encode()+'\r\n').encode()+msg.as_bytes()
    calls=[]
    class Fake:
        def __init__(self,*a,**kw):pass
        def login(self,*a):pass
        def select(self,*a,**kw):return 'OK',[]
        def uid(self,action,*a):
            if action=='search':return 'OK',[b'' if 'FROM' in a else b'1 2']
            calls.append(a)
            if 'HEADER' in a[-1]:
                header=raw if a[0]==b'1' else b'From: unrelated@example.test\r\nSubject: Daily\r\n'
                return 'OK',[(b'1 (RFC822.SIZE '+str(len(raw)).encode()+b')',header)]
            assert a[0]==b'1';return 'OK',[(b'1',raw)]
        def logout(self):pass
    monkeypatch.setattr(mailbox.imaplib,'IMAP4_SSL',Fake)
    monkeypatch.setattr('backend.connector_v3.mailbox.identify_mail_client',lambda _:None)
    result=collect({'host':'imap.163.com','username':'synthetic@example.test'},{'auth_code':'synthetic','mail_target':['imap','synthetic@example.test','imap.163.com',993,'tls','']},
        {'sender':'statements@broker.example','subject':'日结单','suffix':'.pdf'})
    assert base64.b64decode(result['attachments'][0]['data'])==b'SYNTHETIC-PDF'
    assert len([c for c in calls if c[-1]=='(BODY.PEEK[])'])==1


def test_mail_filters_are_user_bound_and_validate_exact_sender():
    from backend.connector_v3.mailbox import resolved_spec
    spec={'sender':'statements@broker.example','subject':'Daily','suffix':'.pdf','sender_field':'sender','subject_field':'topic'}
    assert resolved_spec(spec,{'sender':'forwarder@example.test','topic':'日结单'})['sender']=='forwarder@example.test'
    assert resolved_spec(spec,{})['sender']==spec['sender']
    for sender in ('','*','bad@example.test\r\nFROM other@example.test'):
        with pytest.raises(ConnectorError,match='INPUT'):resolved_spec(spec,{'sender':sender})


def test_header_scan_limit_fails_closed_before_any_body(monkeypatch):
    class Fake:
        def __init__(self,*a,**kw):pass
        def login(self,*a):pass
        def select(self,*a,**kw):return 'OK',[]
        def uid(self,action,*a):
            assert action=='search'
            return 'OK',[b' '.join(str(i).encode() for i in range(201))]
        def logout(self):pass
    monkeypatch.setattr(mailbox.imaplib,'IMAP4_SSL',Fake)
    monkeypatch.setattr('backend.connector_v3.mailbox.identify_mail_client',lambda _:None)
    with pytest.raises(ConnectorError,match='MAIL_SCAN_LIMIT'):
        collect({'host':'imap.163.com','username':'synthetic@example.test'},{'auth_code':'synthetic','mail_target':['imap','synthetic@example.test','imap.163.com',993,'tls','']},
            {'sender':'statements@broker.example','subject':'Daily','suffix':'.pdf'})


def test_empty_mail_has_actionable_error_without_creating_a_task(setup,monkeypatch):
    service,key,_,_=setup;configure_mail(service,key)
    monkeypatch.setattr(mailbox,'execute',lambda *a,**kw:{'attachments':[]})
    with pytest.raises(ConnectorError,match='MAIL_EMPTY'):service.preview(key)
    public=service.connections()[0]
    assert not public['verified'] and not public['state'].get('last_success')
    assert not service.vault.all('snapshot')


def test_graph_attachment_fetch_is_bounded_and_refresh_stays_host_only(monkeypatch):
    from contextlib import nullcontext
    import backend.microsoft as microsoft
    calls=[]
    monkeypatch.setattr(microsoft,'client_factory',lambda:nullcontext(object()))
    monkeypatch.setattr(microsoft,'oauth_post',lambda *_:(200,{'token_type':'Bearer','expires_in':3600,
        'scope':'Mail.Read User.Read','access_token':'synthetic-access-new','refresh_token':'synthetic-refresh-new'}))
    def read(client,token,path,**kwargs):
        calls.append((path,kwargs));assert token=='synthetic-access-new'
        if path.startswith('/me/mailFolders/'):
            return {'value':[{'id':'synthetic-message','from':{'emailAddress':{'address':'statements@broker.example'}},
                'subject':'Synthetic statement','receivedDateTime':'2026-01-01T00:00:00Z'}]}
        if path.endswith('/$value'):
            assert kwargs=={'binary':True,'limit':12*1024*1024};return canonical(statement())
        return {'value':[{'@odata.type':'#microsoft.graph.fileAttachment','id':'synthetic-attachment','name':'synthetic.json','size':100,'isInline':False}]}
    monkeypatch.setattr(microsoft,'graph_read',read)
    result=collect({'username':'synthetic@example.test','mail_provider':'microsoft'},
        {'username':'synthetic@example.test','client_id':'synthetic','refresh_token':'synthetic-refresh','expires_at':0},
        {'sender':'statements@broker.example','subject':'Synthetic statement','suffix':'.json'})
    assert len(result['attachments'])==1 and result['auth']['access_token']=='synthetic-access-new'
    assert all('synthetic-access' not in path for path,_ in calls)


def test_graph_rejects_offsite_pagination(monkeypatch):
    from contextlib import nullcontext
    import backend.microsoft as microsoft
    from backend.source_errors import SyncError
    monkeypatch.setattr(microsoft,'client_factory',lambda:nullcontext(object()))
    monkeypatch.setattr(microsoft,'graph_read',lambda *_:{'value':[],'@odata.nextLink':'https://unauthorized.example/steal'})
    with pytest.raises(SyncError):
        collect({'username':'synthetic@example.test','mail_provider':'microsoft'},
            {'username':'synthetic@example.test','refresh_token':'synthetic','access_token':'synthetic','expires_at':time.time()+3600},
            {'sender':'statements@broker.example','subject':'Synthetic statement','suffix':'.json'})
