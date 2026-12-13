import base64
import secrets
import time
from pathlib import Path
from fastapi import HTTPException
from .package import AdapterError, canonical, digest, inspect_package, permissions, read_json, read_signed_archive
from .runtime import test_package
from .schema import version
from .compatibility import software_compatibility
from .network import fetch, verified_index
from .policy_archive import validate_policy
from ..models import now

BUNDLED = Path(__file__).parent / 'bundled'
OFFICIAL = {'binance': 'org.folio.binance', 'usmart': 'org.folio.usmart', 'licaitong': 'org.folio.licaitong'}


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


class Registry:
    def __init__(self, vault, busy=lambda _: False):
        self.vault, self.busy, self.previews = vault, busy, {}
        from .policies import PolicyStore
        self.policies = PolicyStore(self)

    def preview(self, kind, value, public):
        stamp = time.monotonic()
        self.previews = {k: v for k, v in self.previews.items() if v['expires'] > stamp}
        if len(self.previews) >= 20:
            raise AdapterError('待确认操作过多，请稍后重试。')
        token = secrets.token_urlsafe(24)
        self.previews[token] = {'kind': kind, 'value': value, 'expires': stamp + 900}
        return {'preview_id': token, **public}

    def take(self, token, kind):
        item = self.previews.get(token)
        if not item or item['expires'] < time.monotonic() or item['kind'] != kind:
            raise AdapterError('预览已过期，请重新检查。')
        return item['value']

    def policy(self, ident, expected_digest=None):
        return self.policies.get(ident, expected_digest)

    def load(self, ident, *, inactive=False, package_digest=None):
        if self.vault.get('connector_package',ident):
            raise AdapterError('此平台已迁移到新协议，请使用新连接；旧执行路径已停止。')
        installed = self.vault.get('adapter', ident)
        if not installed or (not inactive and not installed.get('enabled')):
            raise AdapterError('请先安装并启用此平台适配包。')
        selected = package_digest or installed['active']
        if selected not in [v['digest'] for v in installed['versions']]:
            raise AdapterError('未安装此版本。')
        blob = self.vault.get('adapter_blob', selected)
        if not blob:
            raise AdapterError('缺少适配包文件，请重新安装相同版本。')
        package = inspect_package(base64.b64decode(blob['data']))
        release = next(v for v in installed['versions'] if v['digest'] == selected)
        if package['digest'] != selected or package['publisher'] != release.get('publisher', installed['publisher']):
            raise AdapterError('本机适配包校验失败。')
        return package

    def inspect(self, data, *, reinstall=False):
        package = inspect_package(data)
        manifest = package['manifest']
        ident = manifest['id']
        if self.vault.get('connector_package',ident):
            raise AdapterError('此平台已迁移，请导入新协议适配包，不能重新启用旧执行路径。')
        if ident.startswith('org.folio.') and package['publisher'] != official_key():
            raise AdapterError('官方命名空间只能使用受信任官方签名。')
        old = self.vault.get('adapter', ident)
        if old:
            if any(v['version'] == manifest['version'] and v['digest'] != package['digest'] for v in old['versions']):
                raise AdapterError('同一版本的内容不可替换，请开发者发布新版本。')
            if version(manifest['version']) < version(old['manifest']['version']) and not reinstall:
                raise AdapterError('请选择已安装版本回退，不能通过更新降级。')
        if manifest.get('api_policy'):
            embedded = manifest.get('policy_file')
            if embedded:
                checked = self.policies.checked(package['files'][embedded])
                if checked['kind'] != 'policy':
                    raise AdapterError('适配包必须引用策略而不是撤销公告。')
                policy = checked['document']['policy']
                if policy['id'] != manifest['api_policy']:
                    raise AdapterError('接口策略标识不匹配。')
            else:
                policy = self.policy(manifest['api_policy'], manifest['api_policy_hash'])
            if digest(canonical(policy)) != manifest['api_policy_hash']:
                raise AdapterError('接口策略摘要不匹配，必须由维护者核验并重新授权。')
            if set(manifest['operations']) - set(policy['operations']):
                raise AdapterError('包请求了未核验的 API 操作。')
            if policy.get('format_version') == 2 and manifest['protocol_version'] != 2:
                raise AdapterError('此接口策略必须使用协议 2 的主程序身份预检与覆盖校验。')
        if manifest.get('protocol_version') == 2:
            from .policy_schema import validate
            from .gateway import allowed_operations
            allowed_operations(validate(policy), manifest)
        test_package(package)
        public = {k: package[k] for k in ('manifest', 'digest', 'publisher')}
        public.update(permissions=permissions(manifest), previous_permissions=permissions(old['manifest']) if old else [],
                      previous_version=old['manifest']['version'] if old and not old.get('uninstalled') else None,
                      trust_changed=bool(old and (old['manifest'].get('update_url') != manifest.get('update_url') or old['publisher'] != package['publisher'])),
                      previous_publisher=old['publisher'] if old else None,
                      official=package['publisher'] == official_key(),
                      software_compatibility=software_compatibility(ident, trusted_official=package['publisher'] == official_key()))
        if manifest.get('api_policy'):
            public['policy'] = {'policy': policy, 'digest': digest(canonical(policy)), 'publisher': official_key()}
            if old and old['manifest'].get('api_policy_hash'):
                public['previous_policy'] = next((p for p in self.policies.catalog() if p['digest'] == old['manifest']['api_policy_hash']), None)
            public['destinations'] = {'origin': policy['origin'], 'operations': {name: policy['operations'][name] for name in manifest['operations']},
                                      'endpoints': policy.get('endpoints'), 'auth': policy['auth']['kind'], 'read_only_basis': policy['read_only_basis']}
        return self.preview('install', {'data': data, 'package': package, 'expected': old.get('revision') if old else None, 'trust_changed': public['trust_changed']}, public)

    def install(self, token, accepted_digest, accepted_permissions, renew_trust=False):
        value = self.take(token, 'install')
        package = value['package']
        manifest, ident = package['manifest'], package['manifest']['id']
        if accepted_digest != package['digest'] or accepted_permissions != permission_hash(manifest):
            raise AdapterError('请确认本次适配包和实际数据访问范围。')
        if value['trust_changed'] and not renew_trust:
            raise AdapterError('发布者或更新来源变化，必须明确重新建立信任。')
        with self.vault.transaction():
            if self.vault.get('connector_package',ident):
                raise AdapterError('此平台已迁移，请重新检查新版适配包。')
            old = self.vault.get('adapter', ident)
            if (old.get('revision') if old else None) != value['expected']:
                raise AdapterError('适配包已变化，请重新检查。')
            if self.busy(ident):
                raise AdapterError('此平台正在同步，请结束后再切换版本。')
            if manifest.get('api_policy'):
                if manifest.get('policy_file'):
                    self.policies.save(package['files'][manifest['policy_file']])
                self.policy(manifest['api_policy'], manifest['api_policy_hash'])
            versions = list(old['versions']) if old else []
            if not any(v['digest'] == package['digest'] for v in versions):
                versions.append({'version': manifest['version'], 'digest': package['digest'], 'publisher': package['publisher'], 'installed_at': now()})
            record = {'id': ident, 'publisher': package['publisher'], 'active': package['digest'], 'manifest': manifest,
                      'enabled': True, 'versions': versions, 'permissions': accepted_permissions,
                      'revision': secrets.token_hex(16), 'official': package['publisher'] == official_key()}
            self.vault.put('adapter_blob', package['digest'], {'data': base64.b64encode(value['data']).decode()})
            self.vault.put('adapter', ident, record)
            platform = next((k for k, v in OFFICIAL.items() if v == ident), ident)
            if not self.vault.get('platform', platform):
                self.vault.put('platform', platform, {'id': platform, 'name': manifest['name'], 'adapter_id': ident})
            for account in self.vault.all('account'):
                if account['platform_id']==platform:
                    account['partitions']=list(dict.fromkeys([*account['partitions'],*manifest.get('scopes',[])]))
                    self.vault.put('account',account['id'],account)
            if old and (old.get('permissions') != accepted_permissions or value['trust_changed']):
                for connection in self.vault.all('adapter_connection'):
                    if connection['adapter_id'] == ident:
                        connection['schedule']['mode'] = 'off'
                        connection['verified'] = False
                        connection['revision'] = secrets.token_hex(16)
                        self.vault.put('adapter_connection', connection['id'], connection)
                        if value['trust_changed']:
                            self.vault.delete('secret', 'adapter:' + connection['id'])
                if platform in OFFICIAL:
                    for row in self.vault.db.execute("SELECT id FROM records WHERE kind='config'").fetchall():
                        if row[0].startswith(platform + '_'):
                            config = self.vault.get('config', row[0])
                            config.setdefault('schedule', {})['mode'] = 'off'
                            self.vault.put('config', row[0], config)
            self.vault.put('adapter_event', secrets.token_hex(16), {'adapter_id': ident, 'at': now(), 'action': 'install', 'version': manifest['version']})
        self.previews.pop(token, None)
        return {'ok': True, 'id': ident}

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

    def inspect_official(self, ident):
        if ident not in OFFICIAL.values():
            raise AdapterError('未知官方包。')
        return self.inspect((BUNDLED / (ident + '.folio-adapter')).read_bytes())

    def bootstrap_official(self, ident):
        if self.vault.get('adapter', ident):
            return
        preview = self.inspect_official(ident)
        self.install(preview['preview_id'], preview['digest'], permission_hash(preview['manifest']))

    def change(self, ident, action, expected_revision, selected=None):
        with self.vault.transaction():
            if self.vault.get('connector_package',ident):
                raise AdapterError('此平台已迁移，请使用新协议适配包。')
            record = self.vault.get('adapter', ident)
            if not record or record['revision'] != expected_revision or self.busy(ident):
                raise AdapterError('状态已变化或仍在同步，请刷新后重试。')
            if action in ('rollback', 'enable'):
                package = self.load(ident, inactive=True, package_digest=selected if action == 'rollback' else record['active'])
                return self.inspect(base64.b64decode(self.vault.get('adapter_blob', package['digest'])['data']), reinstall=True)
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
            platform = next((k for k, v in OFFICIAL.items() if v == ident), None)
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
        if record['id'] in OFFICIAL.values() and record['publisher'] == official_key():
            return 'bundled'
        return 'manual'

    def updates(self, ident):
        record = self.vault.get('adapter', ident)
        if not record:
            raise AdapterError('适配包尚未安装。')
        channel = self.update_channel(record)
        if channel == 'manual':
            return {'channel': channel, 'releases': [], 'message': '开发者未提供在线更新地址；获得新版 .folio-adapter 文件后，在“平台管理”导入。'}
        if channel == 'bundled':
            path = BUNDLED / (ident + '.folio-adapter')
            if not path.is_file():
                return {'channel': channel, 'releases': [], 'message': '当前应用缺少此官方包的随附文件，请更新或修复持仓簿后重试。'}
            package = inspect_package(path.read_bytes())
            manifest = package['manifest']
            if manifest['id'] != ident or package['publisher'] != official_key():
                raise AdapterError('随附官方包的身份或签名不匹配。')
            if any(v['version'] == manifest['version'] and v['digest'] != package['digest'] for v in record['versions']):
                raise AdapterError('同一版本的内容不可替换，请开发者发布新版本。')
            newer = version(manifest['version']) > version(record['manifest']['version'])
            releases = [{'id': ident, 'version': manifest['version'], 'digest': package['digest'], 'source': 'bundled'}] if newer else []
            message = '发现应用随附的新版，检查并确认后安装。' if newer else '当前应用随附的此包没有更高版本。官方包随持仓簿发布；此检查不访问在线发布源。'
            return {'channel': channel, 'releases': releases, 'message': message}
        data = fetch(record['manifest']['update_url'], network=self.vault.get('settings', 'binance_network', {}), limit=256 * 1024)
        releases = verified_index(data, record['publisher'])
        updates = [r for r in releases if r['id'] == ident and version(r['version']) > version(record['manifest']['version'])]
        return {'channel': channel, 'releases': updates, 'message': '发现新版，请检查版本和权限后安装。' if updates else '此更新源暂未发布更高版本。'}
