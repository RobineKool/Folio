"""Archive metadata and lifecycle only; no retired parser or source runner."""
import secrets
from pathlib import Path
from fastapi import HTTPException
from .package import AdapterError,canonical,digest,permissions,read_json,read_signed_archive
from .compatibility import software_compatibility
from ..models import now
from ..legacy_connectors import LegacyConnectorRetired

BUNDLED = Path(__file__).parent / 'bundled'
# Only the pre-protocol-3 archive uses these native source aliases.
LEGACY_ALIASES = {'binance': 'org.folio.binance', 'usmart': 'org.folio.usmart', 'licaitong': 'org.folio.licaitong'}


def official_key():
    path = BUNDLED / 'trust.json'
    return read_json(path.read_bytes())['publisher'] if path.exists() else None


def permission_hash(manifest):
    fields = {'access': permissions(manifest), 'capabilities': manifest['capabilities'],
                             'api_policy': manifest.get('api_policy'), 'operations': manifest['operations'],
                             'api_policy_hash': manifest.get('api_policy_hash'),
                             'config': manifest['config']}
    if manifest.get('protocol_version') == 2:
        fields.update(protocol_version=2,scopes=manifest['scopes'])
        if manifest.get('selectable_scopes'):fields['selectable_scopes']=True
    return digest(canonical(fields))


class ArchiveRegistry:
    def __init__(self,vault,busy=lambda _:False):
        self.vault,self.busy=vault,busy
        from .policy_archive import PolicyArchive
        self.policies=PolicyArchive(self)

    def policy(self,ident,expected_digest=None):
        return self.policies.get(ident,expected_digest)

    def load(self,*args,**kwargs):
        raise LegacyConnectorRetired()

    def inspect(self,*args,**kwargs):
        raise LegacyConnectorRetired()

    def install(self,*args,**kwargs):
        raise LegacyConnectorRetired()

    def bootstrap_official(self,*args,**kwargs):
        raise LegacyConnectorRetired()

    def updates(self,*args,**kwargs):
        raise LegacyConnectorRetired()

    def catalog(self):
        from ..adapter_cleanup import cleanup_scope
        bundled = []
        for path in sorted(BUNDLED.glob('*.folio-adapter')):
            raw=path.read_bytes()
            archive=read_signed_archive(raw)
            if read_json(archive['files']['manifest.json']).get('protocol_version')==3:
                continue  # Current packages are listed by ConnectorService.
            from .history import archive as historical_archive
            package = historical_archive(raw)
            if self.vault.get('connector_package',package['manifest']['id']):continue
            if package['publisher'] == official_key():
                bundled.append({'id': package['manifest']['id'], 'manifest': package['manifest'],
                                'software_compatibility': software_compatibility(package['manifest']['id'], trusted_official=True)})
        installed = [r for r in self.vault.all('adapter') if not self.vault.get('connector_package',r['id'])]
        with self.vault.transaction():
            snapshots = self.vault.all('snapshot')
            for record in bundled + installed:
                try:
                    record['local_data'] = cleanup_scope(self.vault, record['id'], snapshots)['local_data']
                except HTTPException:
                    record['local_data_error'] = '本地数据归属存在冲突，请先核对导入来源。'
        for record in installed:
            record['software_compatibility'] = software_compatibility(record['id'], trusted_official=record['publisher'] == official_key())
            record['can_clear_data'] = True
            record['missing'] = not bool(self.vault.get('adapter_blob', record['active']))
            record['access'] = permissions(record['manifest'])
            record['update_channel'] = self.update_channel(record)
            if record['manifest'].get('api_policy'):
                try:
                    record['policy_info'] = self.policy(record['manifest']['api_policy'], record['manifest']['api_policy_hash'])
                except AdapterError as exc:
                    record['policy_error'] = str(exc)
        return {'bundled': bundled, 'installed': [r for r in installed if not r.get('uninstalled')],
                'retained': [r for r in installed if r.get('uninstalled')]}


    def change(self, ident, action, expected_revision, selected=None):
        with self.vault.transaction():
            if self.vault.get('connector_package',ident):
                raise AdapterError('此平台已迁移，请使用新协议适配包。')
            record = self.vault.get('adapter', ident)
            if not record or record['revision'] != expected_revision or self.busy(ident):
                raise AdapterError('状态已变化或仍在同步，请刷新后重试。')
            if action in ('rollback', 'enable'):
                raise LegacyConnectorRetired()
            if action not in ('disable', 'uninstall'):
                raise AdapterError('操作不支持。')
            record.update(enabled=False, revision=secrets.token_hex(16))
            record['uninstalled'] = action == 'uninstall'
            self.vault.put('adapter', ident, record)
            for connection in self.vault.all('adapter_connection'):
                if connection['adapter_id'] == ident:
                    connection['schedule']['mode'] = 'off'
                    connection['verified'] = False
                    connection['revision'] = secrets.token_hex(16)
                    self.vault.put('adapter_connection', connection['id'], connection)
                    if action == 'uninstall':
                        self.vault.delete('secret', 'adapter:' + connection['id'])
            platform = next((k for k, v in LEGACY_ALIASES.items() if v == ident), None)
            if platform:
                for key, _ in self.vault.db.execute("SELECT id,payload FROM records WHERE kind='config'").fetchall():
                    if key.startswith(platform + '_'):
                        config = self.vault.get('config', key)
                        config.setdefault('schedule', {})['mode'] = 'off'
                        self.vault.put('config', key, config)
                if action == 'uninstall':
                    if platform == 'binance':
                        self.vault.delete('secret', 'binance')
                    else:
                        native = 'usmart_desktop' if platform == 'usmart' else 'licaitong_web'
                        self.vault.delete('secret', native)
                        if platform == 'usmart':
                            self.vault.delete('secret', 'usmart_desktop_cash')
                        secret = self.vault.get('secret', 'mail', {})
                        secret.pop('pdf_password' if platform == 'usmart' else 'licaitong_pdf_password', None)
                        self.vault.put('secret', 'mail', secret)
            if action == 'uninstall':
                for release in record['versions']:
                    self.vault.delete('adapter_blob', release['digest'])
            self.vault.put('adapter_event', secrets.token_hex(16), {'adapter_id': ident, 'action': action, 'at': now()})
        return {'ok': True}


    def update_channel(self, record):
        if record['manifest'].get('update_url'):
            return 'online'
        if record['id'] in LEGACY_ALIASES.values() and record['publisher'] == official_key():
            return 'bundled'
        return 'manual'
