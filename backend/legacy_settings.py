"""Read old local settings and reject writes to retired credential slots."""
from typing import Literal

from pydantic import BaseModel, Field

LEGACY_NETWORK_KEY = 'binance_network'
LEGACY_NETWORK_ROUTE = '/api/settings/binance-network'
CredentialSlot = Literal['binance', 'mail']


class RetiredFields(BaseModel):
    api_key: str = Field(default='', max_length=300)
    api_secret: str = Field(default='', max_length=300)
    pdf_password: str = Field(default='', max_length=200)
    licaitong_pdf_password: str | None = Field(default=None, max_length=200)

    def retired(self):
        return bool(self.api_key or self.api_secret or self.pdf_password or self.licaitong_pdf_password is not None)


def old_mailbox(vault, fields):
    old = vault.get('config', 'usmart_mail', {})
    return {key: old.get(key, '') for key in fields}


def connection_metadata(vault):
    # Return only populated archive fields, never credential contents.
    from .mail_documents import certificate_accounts
    from .portfolio import latest_snapshots
    accounts = {'usmart_accounts': [s['account'] for s in latest_snapshots(vault) if s['source'] == 'usmart'],
                'licaitong_accounts': certificate_accounts(vault)}
    return {k:v for k,v in accounts.items() if v}
