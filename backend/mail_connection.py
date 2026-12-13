"""Shared mailbox settings and client identification, without platform rules."""
from typing import Literal

from pydantic import BaseModel, Field

from .source_errors import SyncError

PROFILE_FIELDS = ('username', 'host', 'mail_provider')
HOSTS = ('imap.qq.com', 'imap.163.com', 'imap.126.com', 'imap.gmail.com')


class MailConnectionBody(BaseModel):
    username: str = Field(max_length=180)
    host: Literal['imap.qq.com', 'imap.163.com', 'imap.126.com', 'imap.gmail.com'] = 'imap.163.com'
    mail_provider: Literal['imap', 'microsoft'] = 'imap'


def read(vault):
    current = vault.get('config', 'mail_connection')
    if current is None:
        # Read-only compatibility: keep the exact old profile so existing
        # connection/grant digests do not change merely by opening the app.
        current = vault.get('config', 'usmart_mail', {})
    return {key: current.get(key, '') for key in PROFILE_FIELDS}


def save(vault, values):
    body = MailConnectionBody.model_validate(values)
    profile = body.model_dump()
    profile['username'] = profile['username'].strip()
    vault.put('config', 'mail_connection', profile)
    return profile


def identify_mail_client(mailbox):
    """RFC 2971 client identification, without device or personal identifiers."""
    capabilities = {c.decode().upper() if isinstance(c, bytes) else c.upper()
        for c in getattr(mailbox, 'capabilities', ())}
    if 'ID' in capabilities:
        typ, _ = mailbox.xatom('ID', '("name" "Folio Local" "version" "0.2.0")')
        if typ != 'OK':
            raise SyncError('邮箱未接受客户端标识，请检查邮箱的第三方客户端设置。')
