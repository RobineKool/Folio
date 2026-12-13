import hashlib
import secrets
from datetime import datetime, timezone
from ..models import Snapshot, now, Schedule
from ..portfolio import save_snapshot, latest_snapshots, record_observation
from ..identities import stable, current_key
from ..scheduler import next_run
from .package import AdapterError, canonical, digest
from .registry import Registry, OFFICIAL, permission_hash
from .runtime import run_parser
from .schema import ConnectionBody
from .metadata import account_revision
from .legacy_network import query_policy


class AdapterService:
    def __init__(self, vault, busy=lambda _: False):
        self.vault = vault
        self.registry = Registry(vault, busy)
        self.active = set()

    def accounts(self):
        return self.vault.all('account')

    def create_account(self, platform, name):
        name = name.strip()
        if not self.vault.get('platform', platform) or not 1 <= len(name) <= 100:
            raise AdapterError('请选择平台并填写账户名称。')
        key = secrets.token_hex(16)
        adapter = self.vault.get('adapter', self.vault.get('platform', platform).get('adapter_id', platform), {})
        scopes = adapter.get('manifest', {}).get('scopes', [])
        self.vault.put('account', key, {'id': key, 'name': name, 'platform_id': platform, 'partitions': list(dict.fromkeys(['holdings', *scopes])), 'created_at': now()})
        return {'id': key}

    def rename_account(self, key, name):
        with self.vault.transaction():
            account = self.vault.get('account', key)
            if not account or not 1 <= len(name.strip()) <= 100:
                raise AdapterError('账户不存在或名称无效。')
            account['name'] = name.strip()
            self.vault.put('account', key, account)
        return {'ok': True}

    def scope(self, adapter_id, account_id, partition):
        package = self.registry.load(adapter_id)
        platform = next((k for k, v in OFFICIAL.items() if v == adapter_id), adapter_id)
        account = self.vault.get('account', account_id)
        if not account or account['platform_id'] != platform or partition not in account['partitions']:
            raise AdapterError('适配包、账户或分区不匹配。')
        return package, account

    def parse(self, adapter_id, account_id, partition, data=None, password='', *, connection=None, responses=None, parameters=None):
        package, account = self.scope(adapter_id, account_id, partition)
        payload = {'parameters': parameters or {}}
        if responses is not None:
            if 'api' not in package['manifest']['capabilities']:
                raise AdapterError('适配包不支持 API。')
            payload['responses'] = responses
            batch = run_parser(package, payload)
            document_hash = digest(canonical(responses))
        elif data is not None and data.startswith(b'%PDF'):
            if not set(package['manifest']['capabilities']) & {'file_pdf', 'mail'}:
                raise AdapterError('适配包不支持 PDF。')
            batch = run_parser(package, payload, pdf=data, password=password)
            document_hash = digest(data)
        else:
            if data is None or 'file_csv' not in package['manifest']['capabilities']:
                raise AdapterError('请选择此包支持的原始 PDF 或 CSV。')
            try:
                payload['text'] = data.decode('utf-8-sig')
            except UnicodeError:
                raise AdapterError('CSV 必须为 UTF-8 编码。') from None
            batch = run_parser(package, payload)
            document_hash = digest(data)
        if batch.valuation != 'statement':
            raise AdapterError('此导入未提供可核对的来源金额；主程序估值仅限已核验的币安查询。')
        fingerprint = digest((account['platform_id'] + ':' + batch.account_key).encode())
        if account.get('legacy_source') == 'usmart' and account.get('legacy_account', '').startswith('盈立 SG · '):
            if account['legacy_account'] != '盈立 SG · ' + digest(batch.account_key.encode())[:8]:
                raise AdapterError('结单不属于已验证的盈立账户。')
        if account.get('fingerprint') and account['fingerprint'] != fingerprint:
            raise AdapterError('文件属于另一个真实账户，未覆盖现有账户。')
        for other in self.accounts():
            if other['id'] != account_id and other['platform_id'] == account['platform_id'] and other.get('fingerprint') == fingerprint:
                raise AdapterError('同一真实账户已绑定，请选择已有账户。')
        holdings = [h.model_copy(update={'quote_approved': False}) for h in batch.holdings]
        source = next((k for k, v in OFFICIAL.items() if v == adapter_id and k != 'binance'), 'custom.' + adapter_id)
        summary = {'account_fingerprint': fingerprint, 'totals': {k: str(v) for k, v in batch.totals.items()}}
        if source == 'usmart' and batch.cost_activity is not None:
            summary['cost_activity'] = batch.cost_activity.model_dump(mode='json')
        snap = Snapshot(source=source, platform_id=account['platform_id'], account_id=account_id,
                        partition_id=partition, connection_id=connection, account=account.get('legacy_account', account_id),
                        as_of=batch.as_of, holdings=holdings, liabilities=batch.liabilities,
                        warnings=batch.warnings, source_hash=document_hash, method={'usmart': 'statement', 'licaitong': 'certificate'}.get(source, 'adapter'),
                        adapter={'id': adapter_id, 'version': package['manifest']['version'], 'digest': package['digest']},
                        summary=summary)
        return {'snapshot': snap, 'fingerprint': fingerprint, 'document_hash': document_hash,
                'content_hash': digest(canonical({'as_of': batch.as_of.isoformat(), 'holdings': [h.model_dump(mode='json') for h in holdings], 'liabilities': snap.model_dump(mode='json')['liabilities'], 'evidence': summary})),
                'account_revision': account_revision(account)}

    def preview_import(self, adapter_id, account_id, partition, data, password='', reprocess=False):
        parsed = self.parse(adapter_id, account_id, partition, data, password)
        parsed['reprocess'] = reprocess
        return self.preview_parsed(parsed)

    def preview_parsed(self, parsed):
        if 'batches' in parsed:
            from .imports_v2 import preview
            return preview(self, parsed)
        snap = parsed['snapshot']
        latest_snapshots(self.vault)
        previous = self.vault.get('current', current_key(snap.model_dump()))
        parsed['expected_current'] = previous['id'] if previous else None
        old_rows = {(h.get('market', ''), h['symbol']): h for h in previous['holdings']} if previous else {}
        new_rows = {(h.market, h.symbol): h.model_dump(mode='json') for h in snap.holdings}
        diff = {'added': len(new_rows.keys() - old_rows.keys()), 'removed': len(old_rows.keys() - new_rows.keys()),
                'changed': sum(any(str(new_rows[k].get(f)) != str(old_rows[k].get(f)) for f in ('quantity', 'value', 'cost')) for k in new_rows.keys() & old_rows.keys()),
                'historical': bool(previous and snap.as_of < datetime.fromisoformat(previous['as_of']))}
        return self.registry.preview('import', parsed, {'snapshot': snap.model_dump(mode='json'), 'diff': diff, 'account_name': self.vault.get('account', snap.account_id)['name']})

    def query(self, connection):
        package, _ = self.scope(connection['adapter_id'], connection['account_id'], connection['partition_id'])
        policy = self.registry.policy(package['manifest']['api_policy'], package['manifest']['api_policy_hash'])
        if digest(canonical(policy)) != package['manifest']['api_policy_hash']:
            raise AdapterError('接口策略已变化，请重新安装并确认权限。')
        secret = self.vault.get('secret', 'adapter:' + connection['id'], {})
        if package['manifest']['protocol_version'] == 2:
            from .gateway import acquire
            from .imports_v2 import bind
            acquired = acquire(policy, package['manifest'], secret, connection['parameters'],
                scopes=connection['partition_map'], network=self.vault.get('settings', 'binance_network', {}))
            result = run_parser(package, acquired.payload())
            return bind(self, connection, package, acquired, result)
        if policy['auth']['kind'] == 'binance_hmac':
            if connection['adapter_id'] != OFFICIAL['binance']:
                raise AdapterError('此认证策略仅对官方币安的已核验操作开放。')
            return self.query_binance(connection, package, secret)
        responses = query_policy(policy, package['manifest']['operations'], secret, connection['parameters'], network=self.vault.get('settings', 'binance_network', {}))
        return self.parse(connection['adapter_id'], connection['account_id'], connection['partition_id'], connection=connection['id'], responses=responses, parameters=connection['parameters'])

    def query_binance(self, connection, package, secret):
        from ..connectors import Binance
        wallet = connection['parameters'].get('wallet', 'spot')
        if wallet not in ('spot', 'earn', 'funding') or wallet not in package['manifest']['operations']:
            raise AdapterError('请选择 spot、earn 或 funding 钱包；美股基线和成本核对使用对应连接。')
        client = Binance(secret.get('api_key', ''), secret.get('api_secret', ''), network=self.vault.get('settings', 'binance_network', {}))
        try:
            snap = client.crypto('binance_' + wallet, package)
        finally:
            client.close()
        account = self.vault.get('account', connection['account_id'])
        fingerprint = digest(('binance:' + snap.summary['connection_ref']).encode())
        if account.get('fingerprint') and account['fingerprint'] != fingerprint:
            raise AdapterError('API 身份与已核对账户不一致。')
        if account.get('legacy_source') and account['legacy_source'] != snap.source:
            raise AdapterError('钱包与已有账户范围不匹配。')
        snap.account_id, snap.platform_id, snap.partition_id = account['id'], 'binance', connection['partition_id']
        snap.connection_id = connection['id']
        snap.account = account.get('legacy_account', account['id'])
        snap.source_hash = digest(canonical(snap.model_dump(mode='json', exclude={'fetched_at'})))
        return {'snapshot': snap, 'fingerprint': fingerprint, 'document_hash': snap.source_hash, 'content_hash': snap.source_hash,
                'account_revision': account_revision(account), 'connection_revision': connection['revision']}

    def preview_api(self, key):
        with self.vault.lock:
            connection = self.vault.get('adapter_connection', key)
            if not connection or connection['kind'] != 'api' or key in self.active:
                raise AdapterError('API 连接不存在或正在运行。')
            self.active.add(key)
        try:
            parsed = self.query(connection)
            parsed['connection_revision'] = connection['revision']
            return self.preview_parsed(parsed)
        finally:
            with self.vault.lock:
                self.active.discard(key)

    def save_parsed(self, parsed, *, automatic=False, approve_quotes=False):
        if 'batches' in parsed:
            from .imports_v2 import save
            return save(self, parsed, automatic=automatic, approve_quotes=approve_quotes)
        snap = parsed['snapshot']
        with self.vault.transaction():
            package, account = self.scope(snap.adapter['id'], snap.account_id, snap.partition_id)
            if package['digest'] != snap.adapter['digest'] or account_revision(account) != parsed['account_revision']:
                raise AdapterError('解析版本或账户状态已变化，请重新预览。')
            if parsed.get('connection_revision') != (self.vault.get('adapter_connection', snap.connection_id, {}).get('revision') if snap.connection_id and 'connection_revision' in parsed else None):
                raise AdapterError('连接已变化，请重新预览。')
            current = self.vault.get('current', current_key(snap.model_dump()))
            if 'expected_current' in parsed and (current['id'] if current else None) != parsed['expected_current']:
                raise AdapterError('持仓已更新，请重新预览。')
            doc_key = stable('document', snap.account_id, snap.partition_id, parsed['document_hash'])
            previous = self.vault.get('adapter_document', doc_key)
            if previous and previous['content_hash'] != parsed['content_hash']:
                if not parsed.get('reprocess') or automatic:
                    raise AdapterError('同一来源出现不同解析结果，请使用重新解析并核对更正。')
                snap.supersedes = previous['snapshot_id']
                snap.source_hash = digest((parsed['document_hash'] + parsed['content_hash']).encode())
            if approve_quotes:
                for holding in snap.holdings:
                    if snap.adapter.get('protocol') == 2 and holding.market not in snap.summary.get('quote_markets',[]):
                        continue
                    self.vault.put('quote_approval', stable('quote', snap.account_id, holding.market, holding.symbol), {'account_id': snap.account_id, 'market': holding.market, 'symbol': holding.symbol})
            for holding in snap.holdings:
                holding.quote_approved = bool(self.vault.get('quote_approval', stable('quote', snap.account_id, holding.market, holding.symbol)))
            saved = {'id': previous['snapshot_id'], 'duplicate': True} if previous and previous['content_hash'] == parsed['content_hash'] else save_snapshot(self.vault, snap)
            account = self.vault.get('account', account['id'])
            account['fingerprint'] = parsed['fingerprint']
            self.vault.put('account', account['id'], account)
            self.vault.put('adapter_document', doc_key, {'id': doc_key, 'snapshot_id': saved['id'],
                'content_hash': parsed['content_hash'], 'document_hash': parsed['document_hash'],
                'adapter': snap.adapter, 'account_id': snap.account_id, 'partition_id': snap.partition_id})
            for connection in ([] if automatic else self.vault.all('adapter_connection')):
                if (connection['adapter_id'], connection['account_id'], connection['partition_id']) == (snap.adapter['id'], snap.account_id, snap.partition_id):
                    connection['verified'] = True
                    connection['permissions'] = permission_hash(package['manifest'])
                    connection['revision'] = secrets.token_hex(16)
                    self.vault.put('adapter_connection', connection['id'], connection)
            return saved

    def commit(self, token, approve_quotes=False):
        parsed = self.registry.take(token, 'import')
        result = self.save_parsed(parsed, approve_quotes=approve_quotes)
        # A confirmed first snapshot is a successful import, even before a timer runs.
        entries = parsed.get('batches', [parsed])
        targets = {(p['snapshot'].adapter['id'], p['snapshot'].account_id, p['snapshot'].partition_id) for p in entries if not p['snapshot'].connection_id}
        queried = {p['snapshot'].connection_id for p in entries if p['snapshot'].connection_id}
        with self.vault.transaction():
            for connection in self.vault.all('adapter_connection'):
                partitions = connection.get('partition_map', {}).values() or [connection['partition_id']]
                if connection.get('verified') and (connection['id'] in queried or any((connection['adapter_id'], connection['account_id'], p) in targets for p in partitions)):
                    state = self.vault.get('adapter_job', connection['id'], {})
                    state.update(last_success=now(), status='success', message='首次持仓核对已保存，可设置同步计划。')
                    self.vault.put('adapter_job', connection['id'], state)
        from ..asset_visibility import restore_import
        restore_import(self.vault, result)
        self.registry.previews.pop(token, None)
        record_observation(self.vault, self.vault.get('settings', 'general', {'base': 'USD'})['base'])
        return result

    def configure(self, body: ConnectionBody, key=None):
        package, account = self.scope(body.adapter_id, body.account_id, body.partition_id)
        if package['manifest']['protocol_version'] == 2:
            from .gateway import selected_scopes
            selected_scopes(package['manifest'],body.partition_map)
            if (len(set(body.partition_map.values())) != len(body.partition_map)
                    or not set(body.partition_map.values()) <= set(account['partitions'])):
                raise AdapterError('请为每个核验范围绑定不同的已有账户分区。')
        elif body.partition_map:
            raise AdapterError('此包不支持多范围连接。')
        if body.kind not in package['manifest']['capabilities']:
            raise AdapterError('适配包不支持此连接方式。')
        if body.kind == 'mail' and (not body.sender.strip() or not body.subject.strip()):
            raise AdapterError('邮件连接必须同时限定发件人和主题。')
        allowed = {f['key'] for f in package['manifest']['config']}
        if set(body.parameters) - allowed or any(len(v) > 300 for v in body.parameters.values()):
            raise AdapterError('包含未声明的连接参数。')
        with self.vault.transaction():
            if body.partition_map:self.check_scope_bindings(body.account_id, body.partition_map)
            old = self.vault.get('adapter_connection', key) if key else None
            if key and (not old or old['revision'] != body.expected_revision or key in self.active):
                raise AdapterError('连接状态已变化或正在同步。')
            same = old and all(old[k] == getattr(body, k) for k in ('adapter_id', 'account_id', 'partition_id', 'kind', 'sender', 'subject', 'parameters')) and old.get('partition_map', {}) == body.partition_map
            verified = bool(same and old.get('verified') and old.get('permissions') == permission_hash(package['manifest']))
            if body.schedule.mode != 'off' and not verified:
                raise AdapterError('请先保存连接，并导入一份样本核对账户后开启计划。')
            key = key or secrets.token_hex(16)
            record = {**body.model_dump(mode='json', exclude={'expected_revision'}), 'id': key,
                      'verified': verified, 'permissions': permission_hash(package['manifest']), 'revision': secrets.token_hex(16)}
            if body.schedule.mode != 'off':
                web = self.vault.get('secret', 'licaitong_web', {})
                if web.get('account_id') == body.account_id:
                    config = self.vault.get('config', 'licaitong_web', {})
                    config.setdefault('schedule', {})['mode'] = 'off'
                    self.vault.put('config', 'licaitong_web', config)
                legacy = account.get('legacy_source')
                if legacy:
                    legacy = legacy + '_mail' if legacy in ('usmart', 'licaitong') else legacy
                    config = self.vault.get('config', legacy)
                    if config:
                        config.setdefault('schedule', {})['mode'] = 'off'
                        self.vault.put('config', legacy, config)
                for other in self.vault.all('adapter_connection'):
                    if other['id'] != key and other['account_id'] == body.account_id and set(other.get('partition_map', {}).values() or [other['partition_id']]) & set(body.partition_map.values() or [body.partition_id]):
                        other['schedule']['mode'] = 'off'
                        other['revision'] = secrets.token_hex(16)
                        self.vault.put('adapter_connection', other['id'], other)
            self.vault.put('adapter_connection', key, record)
            if not same:
                self.vault.delete('adapter_blocked', key)
            job = self.vault.get('adapter_job', key, {})
            job['next_run'] = next_run(body.schedule, datetime.now(timezone.utc)).isoformat() if body.schedule.mode != 'off' else None
            if not verified:
                job.update(status='review_required', message='请在配置账户中完成首次核对。')
            self.vault.put('adapter_job', key, job)
        return record

    def check_scope_bindings(self, account_id, mapping):
        # A source range cannot acquire a second current partition, nor replace another range.
        bindings=[]
        for c in self.vault.all('adapter_connection'):
            if c['account_id']==account_id:bindings.extend(c.get('partition_map',{}).items())
        for snap in self.vault.all('current'):
            scope=snap.get('summary',{}).get('acquisition',{}).get('scope')
            if snap.get('account_id')==account_id and scope:bindings.append((scope,snap['partition_id']))
        for scope,partition in mapping.items():
            if any((s==scope)!=(p==partition) for s,p in bindings):
                raise AdapterError('V2_SCOPE_BINDING：此来源范围已绑定其他分区，或分区属于另一范围；请沿用原绑定以免重复计算资产。')

    def run(self, key, *, manual=False, scheduled=False):
        with self.vault.lock:
            if key in self.active:
                return False
            connection = self.vault.get('adapter_connection', key)
            if scheduled and (not connection or connection['schedule']['mode'] == 'off'):
                return False
            if not connection or not connection['verified']:
                raise AdapterError('请先完成首次样本核对。')
            package = self.registry.load(connection['adapter_id'])
            if connection['permissions'] != permission_hash(package['manifest']):
                raise AdapterError('权限已变化，请重新核对。')
            self.active.add(key)
        run_adapter = {'id': connection['adapter_id'], 'version': package['manifest']['version'], 'digest': package['digest']}
        if package['manifest'].get('protocol_version') == 2:
            run_adapter.update(protocol=2, policy={'id':package['manifest']['api_policy'],'digest':package['manifest']['api_policy_hash']})
            try:
                run_adapter['policy']['version'] = self.registry.policy(package['manifest']['api_policy'],package['manifest']['api_policy_hash'])['version']
            except AdapterError:
                pass
        job = {**self.vault.get('adapter_job', key, {}), 'status': 'running', 'last_attempt': now()}
        self.vault.put('adapter_job', key, job)
        try:
            secret = self.vault.get('secret', 'adapter:' + key, {})
            if connection['kind'] == 'mail':
                from .mail import sync_adapter_mail
                count = sync_adapter_mail(self, connection, secret)
            else:
                parsed = self.query(connection)
                self.save_parsed(parsed, automatic=True)
                count = len(parsed.get('batches', [parsed]))
            if manual:
                from ..asset_visibility import restore_scopes
                partitions = set(connection.get('partition_map', {}).values() or [connection['partition_id']])
                restore_scopes(self.vault, [s for s in latest_snapshots(self.vault)
                    if s.get('account_id') == connection['account_id'] and s.get('partition_id') in partitions], before=job['last_attempt'])
            job.update(status='success', last_success=now(), message=f'已处理 {count} 份持仓。')
            record_observation(self.vault, self.vault.get('settings', 'general', {'base': 'USD'})['base'])
        except Exception as exc:
            job.update(status='error', message=str(exc) if isinstance(exc, AdapterError) else '同步失败，保留上次成功持仓。')
        finally:
            job['next_run'] = next_run(Schedule.model_validate(connection['schedule']), datetime.now(timezone.utc)).isoformat() if connection['schedule']['mode'] != 'off' else None
            with self.vault.transaction():
                self.vault.put('adapter_job', key, job)
                ident = secrets.token_hex(16)
                self.vault.put('import_run', ident, {'id': ident, 'connection_id': key, 'adapter': run_adapter, 'at': now(), **job})
            with self.vault.lock:
                self.active.discard(key)
        return True
