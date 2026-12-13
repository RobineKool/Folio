"""Historical mailbox execution for explicit legacy library replay only.

Current OAuth/Graph and document ownership modules do not import this runner.
"""
import hashlib
import json
import time
from datetime import datetime,timedelta,timezone
from urllib.parse import quote,urlencode
from .. import microsoft as shared
from ..source_errors import SyncError
from ..models import now
from ..portfolio import save_snapshot
from ..mail_documents import certificate_accounts,check_certificate_account

GRAPH,REAUTH=shared.GRAPH,shared.REAUTH

def client_factory():
    return shared.client_factory()

def graph_read(*args,**kwargs):
    return shared.graph_read(*args,**kwargs)

def checked_next_link(*args,**kwargs):
    return shared.checked_next_link(*args,**kwargs)

def parse_statement_isolated(*args, **kwargs):
    # Compatibility for synthetic history baselines; OAuth and current mailbox
    # transport do not import this retired parser during app startup.
    from ..usmart import parse_statement_isolated as parse
    return parse(*args, **kwargs)


def parse_certificate_isolated(*args, **kwargs):
    # Retained for history baselines; ordinary mailbox settings do not load a
    # platform parser. New source execution goes through ConnectorService.
    from ..licaitong import parse_certificate_isolated as parse
    return parse(*args, **kwargs)


def parse_mail_certificate(vault, data, password, config):
    snap = parse_certificate_isolated(data, password, config['expected_account'])
    check_certificate_account(vault, snap, require_known=True)
    return snap


def sync_microsoft(vault, config, secret, auth, handler=None):
    certificate = config.get('document_kind') == 'licaitong'
    if not all(config.get(k) for k in ('username', 'sender', 'subject', 'expected_account')) or (handler is None and not certificate and not secret.get('pdf_password')):
        raise SyncError('请先设置邮件发件人、主题与已验证账户；盈立结单还需要 PDF 密码。')
    if certificate and config['expected_account'] not in certificate_accounts(vault):
        raise SyncError('请先手动导入一份理财通资产证明以验证账户。')
    password = secret.get('licaitong_pdf_password', '') if certificate else secret.get('pdf_password', '')
    label = '资产证明' if certificate else '结单'
    token = auth.access_token(config)
    identity = vault.get('secret', 'microsoft')['account_id']
    fingerprint = hashlib.sha256(json.dumps([identity, config['sender'], config['subject'], config['expected_account'], config.get('document_kind', 'usmart')]).encode()).hexdigest()
    state = vault.get('graph_mail_state', fingerprint, {})
    since = (datetime.now(timezone.utc) - timedelta(days=45)).strftime('%Y-%m-%dT%H:%M:%SZ')
    seen = {k: v for k, v in state.get('seen', {}).items() if v >= since}
    resource = '/me/mailFolders/inbox/messages'
    initial = resource + '?' + urlencode({'$select': 'id,from,subject,receivedDateTime,hasAttachments',
        '$filter': 'receivedDateTime ge ' + since, '$orderby': 'receivedDateTime asc', '$top': '50'})
    path = checked_next_link(state.get('next_url'), resource) or initial
    imported, examined, matched = 0, 0, 0
    deadline = time.monotonic() + 180
    with client_factory() as client:
        refreshed = False

        def read(path, **kwargs):
            nonlocal token, refreshed
            if time.monotonic() > deadline:
                raise SyncError('本次邮件检查达到 3 分钟，下次从已完成的位置继续。')
            try:
                return graph_read(client, token, path, **kwargs)
            except SyncError as exc:
                if str(exc) != REAUTH or refreshed:
                    raise
                refreshed = True
                token = auth.access_token(config, force=True)
                return graph_read(client, token, path, **kwargs)

        def checkpoint(next_path):
            vault.put('graph_mail_state', fingerprint, {'seen': seen, 'next_url': GRAPH + next_path if next_path else None})

        for _ in range(10):
            page = read(path)
            if not isinstance(page.get('value'), list):
                raise SyncError('微软收件箱分页格式异常。')
            for message in page['value']:
                ident, received = message['id'], message['receivedDateTime']
                digest = hashlib.sha256(ident.encode()).hexdigest()
                if digest in seen:
                    continue
                sender = (message.get('from') or {}).get('emailAddress', {}).get('address', '').strip().casefold()
                if sender == config['sender'].strip().casefold() and config['subject'] in (message.get('subject') or ''):
                    matched += 1
                    if handler:
                        handler.begin('graph_mail_state', fingerprint, {'seen': {**seen, digest: received}, 'next_url': GRAPH + path if path else None})
                    attach_resource = '/me/messages/' + quote(ident, safe='') + '/attachments'
                    attach_path = attach_resource + '?$select=id,name,contentType,size,isInline'
                    snapshots = []
                    attachment_count = 0
                    while attach_path:
                        attachments = read(attach_path)
                        for attachment in attachments['value']:
                            attachment_count += 1
                            if attachment_count > 50:
                                raise SyncError('结单附件数量异常，请人工核对。')
                            if attachment.get('contentType') == 'application/pdf' or str(attachment.get('name', '')).lower().endswith('.pdf'):
                                if attachment.get('@odata.type') != '#microsoft.graph.fileAttachment' or not 0 < int(attachment.get('size', 0)) <= 12 * 1024 * 1024:
                                    raise SyncError('结单附件类型或大小不受支持，请人工导入原始 PDF。')
                                data = read(attach_resource + '/' + quote(attachment['id'], safe='') + '/$value', binary=True, limit=12 * 1024 * 1024)
                                snap = handler.parse(data, password) if handler else (parse_mail_certificate(vault, data, password, config) if certificate else parse_statement_isolated(data, password))
                                if handler is None and not certificate and snap.account != config['expected_account']:
                                    raise SyncError('结单账户与预先验证的盈立账户不一致，已停止自动导入。')
                                snapshots.append(snap)
                        attach_path = checked_next_link(attachments.get('@odata.nextLink'), attach_resource)
                    if not snapshots:
                        raise SyncError('匹配邮件未发现原始 PDF 附件，请核对转发是否保留附件。')
                    # Validate all PDFs in one mail before committing any of them.
                    with vault.transaction():
                        imported += sum(int(not (handler.save(snap) if handler else save_snapshot(vault, snap))['duplicate']) for snap in snapshots)
                        seen[digest] = received
                        checkpoint(path)
                        if handler:
                            handler.finish()
                seen[digest] = received
                examined += 1
                checkpoint(path)
                if examined >= 50:
                    return f'检查 {examined} 封新邮件，匹配 {matched} 封，新增 {imported} 份{label}；下次继续检查。'
            path = checked_next_link(page.get('@odata.nextLink'), resource)
            checkpoint(path)
            if not path:
                return f'检查 {examined} 封新邮件，匹配 {matched} 封，新增 {imported} 份{label}；重复附件已忽略。'
    return f'已检查 10 页邮件，新增 {imported} 份{label}；下次继续检查。'
