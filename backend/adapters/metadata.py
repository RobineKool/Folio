"""Legacy package/account metadata for migration and history, without a runner."""
import base64

from .package import AdapterError,canonical,digest
from .archive_registry import ArchiveRegistry as Registry


def account_revision(account):
    return digest(canonical({k: v for k, v in account.items() if k != 'legacy_markets'}))


class LegacyAdapterMetadata:
    def __init__(self, vault, busy=lambda _: False):
        self.vault = vault
        self.registry = Registry(vault, busy)
        self.active = set()

    def accounts(self):
        return self.vault.all('account')

    def export(self, ident):
        from .history import archive
        record = self.vault.get('adapter', ident)
        if not record:
            raise AdapterError('历史适配包不存在。')
        selected = record['active']
        release = next((item for item in record['versions'] if item['digest'] == selected), None)
        blob = self.vault.get('adapter_blob', selected)
        if not release or not blob:
            raise AdapterError('历史适配包文件未保留。')
        package = archive(base64.b64decode(blob['data']))
        if (package['digest'] != selected or package['manifest']['id'] != ident or
                package['publisher'] != release.get('publisher', record['publisher'])):
            raise AdapterError('历史适配包与保存记录不一致。')
        return package

    def rename_account(self, key, name):
        with self.vault.transaction():
            account = self.vault.get('account', key)
            if not account or not 1 <= len(name.strip()) <= 100:
                raise AdapterError('账户不存在或名称无效。')
            account['name'] = name.strip()
            self.vault.put('account', key, account)
        return {'ok': True}
