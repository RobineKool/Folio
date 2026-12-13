"""Read-only mailbox transport. Addresses come from the host's mailbox connection."""
import base64
import email
import imaplib
import re
import ssl
import time
from datetime import datetime,timedelta,timezone
from email import policy
from email.header import decode_header,make_header
from email.utils import getaddresses
from urllib.parse import quote,urlencode

from pydantic import Field

from ..adapters.package import canonical,digest
from ..mail_connection import read as shared_profile, identify_mail_client
from .broker import Observation
from .errors import ConnectorError
from .files import FileBroker
from .isolate import execute
from .schema import Strict,Name


class MailSpec(Strict):
    sender: str = Field(pattern=r'^[A-Za-z0-9_.+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$',max_length=180)
    subject: str = Field(min_length=1,max_length=180)
    suffix: str = Field(pattern=r'^\.(?:pdf|csv|json|txt)$')
    days: int = Field(default=45,ge=1,le=90)
    max_messages: int = Field(default=50,ge=1,le=50)
    max_attachments: int = Field(default=10,ge=1,le=50)
    sender_field: Name | None = None
    subject_field: Name | None = None


def resolved_spec(spec,config):
    """Only host-bound user configuration can override declared mail filters."""
    rules=MailSpec.model_validate(spec)
    values=rules.model_dump(exclude={'sender_field','subject_field'})
    for name in ('sender','subject'):
        field=getattr(rules,name+'_field')
        if field:
            value=config.get(field,values[name])
            if not isinstance(value,str):raise ConnectorError('INPUT')
            values[name]=value.strip()
    try:return MailSpec.model_validate(values).model_dump(exclude={'sender_field','subject_field'})
    except ValueError:raise ConnectorError('INPUT') from None


def matches_header(header,rules):
    # Decode the raw field before parsing addresses: some forwarders encode the
    # whole From field, which HeaderRegistry otherwise quotes as a display name.
    fields=[value for name,value in header.raw_items() if name.casefold()=='from']
    if len(fields)!=1:return False
    try:addresses=getaddresses([str(make_header(decode_header(fields[0])))])
    except (ValueError,LookupError,UnicodeError):return False
    return (len(addresses)==1 and addresses[0][1].casefold()==rules.sender.casefold()
        and rules.subject in str(header.get('Subject','')))


def collect(config,credentials,spec):
    rules=MailSpec.model_validate(spec)
    attachments=[]
    total=0
    def add(data,received):
        nonlocal total
        total+=len(data)
        if not data or len(data)>12*1024*1024 or total>10*1024*1024 or len(attachments)>=rules.max_attachments:
            raise ConnectorError('LIMIT')
        attachments.append({'data':base64.b64encode(data).decode(),'source_hash':digest(data),'received_at':received})
    if config.get('mail_provider')=='microsoft':
        from ..microsoft import client_factory,oauth_post,SCOPES,token_record,graph_read,checked_next_link
        record=credentials
        if record.get('needs_auth') or not record.get('refresh_token') or record.get('username')!=config['username'].strip().casefold():
            raise ConnectorError('LOGIN_REQUIRED')
        with client_factory() as client:
            if record.get('expires_at',0)<=time.time()+120:
                status,value=oauth_post(client,'/token',{'client_id':record['client_id'],'grant_type':'refresh_token',
                    'refresh_token':record['refresh_token'],'scope':SCOPES})
                if status!=200:raise ConnectorError('LOGIN_REQUIRED')
                record=token_record(value,record)
            token=record['access_token']
            since=(datetime.now(timezone.utc)-timedelta(days=rules.days)).strftime('%Y-%m-%dT%H:%M:%SZ')
            resource='/me/mailFolders/inbox/messages'
            path=resource+'?'+urlencode({'$select':'id,from,subject,receivedDateTime',
                '$filter':f"receivedDateTime ge {since} and from/emailAddress/address eq '{rules.sender}'",'$top':'50'})
            count=0
            while path:
                page=graph_read(client,token,path)
                if not isinstance(page.get('value'),list):raise ConnectorError('INCOMPLETE')
                for message in page['value']:
                    count+=1
                    if count>rules.max_messages:raise ConnectorError('LIMIT')
                    sender=(message.get('from') or {}).get('emailAddress',{}).get('address','').casefold()
                    if sender!=rules.sender.casefold() or rules.subject not in message.get('subject',''):continue
                    attach_resource='/me/messages/'+quote(message['id'],safe='')+'/attachments'
                    attach_path=attach_resource+'?$select=id,name,size,isInline'
                    seen_attachments=0
                    while attach_path:
                        page_attach=graph_read(client,token,attach_path)
                        for attachment in page_attach['value']:
                            seen_attachments+=1
                            if seen_attachments>50:raise ConnectorError('LIMIT')
                            if attachment.get('isInline') or not attachment.get('name','').lower().endswith(rules.suffix):continue
                            if attachment.get('@odata.type')!='#microsoft.graph.fileAttachment' or not 0<int(attachment['size'])<=12*1024*1024:
                                raise ConnectorError('INPUT')
                            data=graph_read(client,token,attach_resource+'/'+quote(attachment['id'],safe='')+'/$value',binary=True,limit=12*1024*1024)
                            add(data,message['receivedDateTime'])
                        attach_path=checked_next_link(page_attach.get('@odata.nextLink'),attach_resource)
                path=checked_next_link(page.get('@odata.nextLink'),resource)
        return {'attachments':attachments,'auth':record}
    host=config.get('host')
    if host not in ('imap.qq.com','imap.163.com','imap.126.com','imap.gmail.com') or not credentials.get('auth_code'):
        raise ConnectorError('LOGIN_REQUIRED')
    client=imaplib.IMAP4_SSL(host,993,ssl_context=ssl.create_default_context(),timeout=20)
    try:
        client.login(config['username'],credentials['auth_code'])
        identify_mail_client(client)
        typ,_=client.select('INBOX',readonly=True)
        if typ!='OK':raise ConnectorError('LOGIN_REQUIRED')
        since=(datetime.now()-timedelta(days=rules.days)).strftime('%d-%b-%Y')
        # Some IMAP servers miss RFC 2047 encoded From headers after forwarding.
        # Inspect bounded metadata locally; never fetch unrelated message bodies.
        typ,result=client.uid('search',None,'SINCE',since)
        if typ!='OK':raise ConnectorError('INCOMPLETE')
        uids=result[0].split()
        if len(uids)>200:raise ConnectorError('MAIL_SCAN_LIMIT')
        matched=0
        for uid in uids:
            typ,result=client.uid('fetch',uid,'(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])')
            headers=[v for v in result if isinstance(v,tuple)]
            if typ!='OK' or len(headers)!=1:raise ConnectorError('INCOMPLETE')
            header=email.message_from_bytes(headers[0][1],policy=policy.default)
            if not matches_header(header,rules):continue
            matched+=1
            if matched>rules.max_messages:raise ConnectorError('LIMIT')
            size=re.search(rb'RFC822.SIZE (\d+)',headers[0][0])
            if not size or int(size[1])>14*1024*1024:raise ConnectorError('LIMIT')
            typ,result=client.uid('fetch',uid,'(BODY.PEEK[])')
            raw=next((v[1] for v in result if isinstance(v,tuple)),None)
            if typ!='OK' or not raw or len(raw)>14*1024*1024:raise ConnectorError('INCOMPLETE')
            message=email.message_from_bytes(raw,policy=policy.default)
            for part in message.walk():
                if str(part.get_filename() or '').lower().endswith(rules.suffix):
                    add(part.get_payload(decode=True) or b'',str(header.get('Date',''))[:100])
        return {'attachments':attachments}
    finally:
        try:client.logout()
        except Exception:pass


def mailbox_binding(vault):
    profile=shared_profile(vault)
    if profile['mail_provider']=='microsoft':
        secret=vault.get('secret','microsoft',{})
        auth={k:secret.get(k) for k in ('account_id','username','client_id','connected_at','needs_auth')}
        auth['connected']=bool(secret.get('refresh_token'))
    else:
        auth={'auth_code':vault.get('secret','mail',{}).get('auth_code')}
    # This digest stays in the encrypted host record; never expose it to guests/UI.
    return digest(canonical([profile,auth]))


class MailboxBroker(FileBroker):
    capabilities=FileBroker.capabilities|frozenset({'mail.attachments'})

    def __init__(self,vault,password='',config=None):
        super().__init__(password=password)
        self.vault=vault
        self.profile=shared_profile(vault)
        self.binding=mailbox_binding(vault)
        self.handles={}
        self.mail_read=False
        self.config=dict(config or {})

    def validate(self,operation):
        if operation.capability=='mail.attachments':
            try:
                MailSpec.model_validate(operation.spec)
                if operation.parameters:raise ValueError()
            except Exception:raise ConnectorError('OPERATION') from None
        else:
            super().validate(operation)

    def execute(self,operation,arguments,*,deadline,cancel):
        if mailbox_binding(self.vault)!=self.binding:raise ConnectorError('AUTHORIZATION')
        if operation.capability=='mail.attachments':
            self.validate(operation)
            if arguments or self.mail_read:raise ConnectorError('OPERATION')
            secret_id='microsoft' if self.profile['mail_provider']=='microsoft' else 'mail'
            original=self.vault.get('secret',secret_id,{})
            result=execute('mail',{'config':self.profile,'credentials':original,'spec':resolved_spec(operation.spec,self.config)},deadline=deadline,cancel=cancel)
            with self.vault.transaction():
                if shared_profile(self.vault)!=self.profile or self.vault.get('secret',secret_id,{})!=original:
                    raise ConnectorError('AUTHORIZATION')
                if result.get('auth'):self.vault.put('secret',secret_id,result['auth'])
            self.mail_read=True
            if not result['attachments']:raise ConnectorError('MAIL_EMPTY')
            items=[]
            import secrets
            for attachment in result['attachments']:
                handle=secrets.token_urlsafe(24)
                self.handles[handle]=base64.b64decode(attachment['data'],validate=True)
                items.append({'handle':handle,'source_hash':attachment['source_hash']})
            return Observation({'items':items},True,not items)
        if 'handle' in arguments:
            handle=arguments['handle']
            if handle not in self.handles:raise ConnectorError('AUTHORIZATION')
            self.data=self.handles[handle]
        return super().execute(operation,arguments,deadline=deadline,cancel=cancel)

    def close(self):
        super().close()
        self.handles.clear()
