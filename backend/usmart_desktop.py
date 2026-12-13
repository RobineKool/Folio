"""Desktop preview, account binding and scheduled read-only synchronisation."""
import secrets
import threading
import time

from .source_errors import SyncError
from .identities import stable
from .models import Schedule, now
from .adapters.legacy_desktop_data import SOURCE, CASH_SOURCE, PARTITION, CASH_PARTITION, LEGACY_PARTITION, parse_capture, snapshot
from .usmart_desktop_reader import read_account, DesktopWaiting
from .desktop_feedback import SilentNotice


class UsmartDesktop:
    def __init__(self, vault, reader=read_account, *, scope="stocks", lock=None):
        self.vault, self.reader = vault, reader
        if scope not in ('stocks', 'cash'):
            raise ValueError('Unknown desktop scope')
        self.scope = scope
        self.source = CASH_SOURCE if scope == 'cash' else SOURCE
        self.partition = CASH_PARTITION if scope == 'cash' else PARTITION
        self.peer = None
        self.lock = lock or threading.RLock()
        self.flow, self.reading, self.closed = None, False, False
        self.cancel_read = threading.Event()
        self.feedback = None

    def _notice(self, interactive, kind):
        return self.feedback(kind) if interactive and self.feedback else SilentNotice()

    def _expire(self):
        if self.flow and time.monotonic() > self.flow['expires']:
            self.cancel_read.set()
            self.flow = None

    @property
    def busy(self):
        with self.lock:
            self._expire()
            return self.reading or self.flow is not None

    def accounts(self):
        return [{'id': a['id'], 'name': a['name']} for a in self.vault.all('account')
                if a['platform_id'] == 'usmart' and 'holdings' in a['partitions']]

    def status(self):
        with self.lock:
            self._expire()
            saved = self.vault.get('secret', self.source, {})
            flow = self.flow
            return {'connected': bool(saved), 'account_id': saved.get('account_id'),
                'has_imports': any(s.get('connection_id') == self.source and s.get('method') == 'desktop' for s in self.vault.all('current')),
                'account': saved.get('account'), 'identity_hint': saved.get('identity_hint'),
                'accounts': self.accounts(), 'reading': self.reading,
                'flow': {k: flow[k] for k in ('id', 'state', 'message', 'account', 'preview') if k in flow} if flow else None}

    def _versions(self, account_id):
        from .portfolio import latest_snapshots
        latest_snapshots(self.vault)  # Ensure current index exists, without filtering scope versions.
        return sorted(s['id'] for s in self.vault.all('current') if s.get('account_id') == account_id
                      and s.get('partition_id', 'holdings') in ('holdings', LEGACY_PARTITION, self.partition))

    def start(self, account_id=None, account='盈立 SG'):
        with self.lock:
            if self.busy or self.closed or (self.peer and self.peer.busy):
                raise SyncError('请等待桌面读取结束，或取消已有预览。')
            accounts = self.accounts()
            if account_id:
                target = next((a for a in accounts if a['id'] == account_id), None)
                if not target:
                    raise SyncError('请选择已有的盈立 SG 账户。')
                record = self.vault.get('account', account_id)
                account = record.get('legacy_account') or target['name']
            else:
                if accounts:
                    raise SyncError('请选择要更新的已有账户，避免重复统计。')
                account = account.strip()
                if not 1 <= len(account) <= 100:
                    raise SyncError('请填写账户名称。')
                account_id = stable('legacy-account', 'usmart', account)
            flow = {'id': secrets.token_urlsafe(24), 'state': 'reading', 'message': '正在读取盈立 SG 美元现金…' if self.scope == 'cash' else '正在读取盈立 SG 美股与碎股持仓…',
                'account_id': account_id, 'account': account, 'versions': self._versions(account_id),
                'expires': time.monotonic() + 600}
            self.flow, self.reading = flow, True
            self.cancel_read = threading.Event()
            threading.Thread(target=self._preview, args=(flow, self.cancel_read), daemon=True).start()
            return self.status()

    def _preview(self, flow, cancel):
        notice = self._notice(True, 'preview')
        def progress(message):
            notice.update(message)
            with self.lock:
                if self.flow is flow:
                    flow['message'] = message
        try:
            parsed = parse_capture(self.reader(interactive=True, cancel=cancel, progress=progress, scope=self.scope), scope=self.scope)
            progress('正在校验账户与美元现金…' if self.scope == 'cash' else '正在校验账户与持仓完整性…')
            snap = snapshot(parsed, flow['account'], flow['account_id'])
            with self.lock:
                if self.flow is flow and not cancel.is_set() and not self.closed:
                    flow.update(state='ready', message='读取完成，请确认客户端与目标账户一致。',
                        parsed=parsed, snapshot=snap, expires=time.monotonic() + 300,
                        preview={'snapshot': snap.model_dump(mode='json'), 'identity_hint': parsed['identity_hint'],
                            'has_statement': any(s.get('account_id') == flow['account_id'] and s.get('partition_id') == 'holdings'
                                for s in self.vault.all('current'))})
                    notice.finish('ready', '读取完成，尚未保存。请返回持仓簿核对账户与金额，再确认更新。')
                else:
                    notice.finish('cancelled', '读取已取消，本次结果未保存。')
        except Exception as exc:
            with self.lock:
                if self.flow is flow:
                    flow.update(state='error', message=str(exc) if isinstance(exc, SyncError) else '桌面读取失败，原持仓保留。')
            notice.finish('cancelled' if cancel.is_set() else 'error',
                '读取已取消，本次结果未保存。' if cancel.is_set() else str(exc) if isinstance(exc, SyncError) else '桌面读取失败，原持仓保留。')
        finally:
            with self.lock:
                self.reading = False

    def _check_peer_identity(self, account_id, parsed):
        other = self.vault.get('secret', CASH_SOURCE if self.source == SOURCE else SOURCE, {})
        if other.get('account_id') == account_id and not secrets.compare_digest(other.get('identity_hash', ''), parsed['identity_hash']):
            raise SyncError('此本地账户已关联另一盈立账户，请核对美股与现金任务的账户选择；本次未保存。')

    def _save(self, snap):
        from .portfolio import save_snapshot
        if not any(s.get('account_id') == snap.account_id and s.get('partition_id') == 'holdings'
                   for s in self.vault.all('current')):
            snap.warnings[0] = ('本任务仅更新美元现金；其他资产请另行同步或导入结单，金额不代表账户总资产。'
                if self.scope == 'cash' else '本任务仅更新美股；现金请通过现金任务或结单更新，合计不代表账户总资产。')
        account = self.vault.get('account', snap.account_id)
        if not account:
            account = {'id': snap.account_id, 'platform_id': 'usmart', 'name': snap.account,
                'legacy_source': 'usmart', 'legacy_account': snap.account, 'partitions': ['holdings'], 'created_at': now()}
        if self.partition not in account['partitions']:
            account['partitions'].append(self.partition)
        self.vault.put('account', snap.account_id, account)
        return save_snapshot(self.vault, snap)

    def confirm(self, flow_id):
        from .portfolio import record_observation
        with self.lock, self.vault.transaction():
            self._expire()
            flow = self.flow
            if self.reading or not flow or flow['state'] != 'ready' or not secrets.compare_digest(flow['id'], flow_id):
                raise SyncError('预览尚未完成或已失效，请重新读取。')
            if self._versions(flow['account_id']) != flow['versions']:
                raise SyncError('预览期间持仓已变化，请重新读取。')
            self._check_peer_identity(flow['account_id'], flow['parsed'])
            result = self._save(flow['snapshot'])
            from .asset_visibility import restore_scopes
            restore_scopes(self.vault, [s for s in self.vault.all('current') if s['id'] == result['id']], before=flow['snapshot'].fetched_at)
            self.vault.put('secret', self.source, {'account_id': flow['account_id'], 'account': flow['account'],
                'identity_hash': flow['parsed']['identity_hash'], 'identity_hint': flow['parsed']['identity_hint'],
                'revision': secrets.token_hex(16), 'confirmed_at': now()})
            config = self.vault.get('config', self.source, {'schedule': Schedule().model_dump()})
            config['expected_account'] = flow['account']
            self.vault.put('config', self.source, config)
            state = self.vault.get('job', self.source, {})
            message = ('美元现金已确认；美股持仓未改动，可独立设置现金同步计划。'
                if self.scope == 'cash' else '美股持仓已确认；现金未改动，可独立设置美股同步计划。')
            state.update(status='success', last_success=now(), finished_at=now(), message=message)
            self.vault.put('job', self.source, state)
            record_observation(self.vault, self.vault.get('settings', 'general', {'base': 'USD'})['base'])
            self.flow = None
            return {'ok': True, **result}

    def sync(self, *, interactive=False, progress=None, notice=None):
        with self.lock:
            if self.busy or self.closed or (self.peer and self.peer.busy):
                raise SyncError('请先完成桌面预览，或等待当前读取结束。')
            saved = self.vault.get('secret', self.source)
            if not saved:
                raise SyncError('请先读取盈立桌面持仓并确认账户。')
            versions = self._versions(saved['account_id'])
            self.reading = True
            self.cancel_read = threading.Event()
        owns_notice = notice is None
        notice = notice or self._notice(interactive, 'sync')
        def report(message):
            notice.update(message)
            if progress:
                progress(message)
        try:
            report('正在准备盈立 SG 客户端…')
            parsed = parse_capture(self.reader(interactive=interactive, cancel=self.cancel_read, progress=report, scope=self.scope), scope=self.scope)
            report('正在校验账户与美元现金…' if self.scope == 'cash' else '正在校验账户与持仓完整性…')
            if not secrets.compare_digest(parsed['identity_hash'], saved['identity_hash']):
                raise SyncError('盈立客户端已切换账户，请重新预览并确认；原持仓保留。')
            with self.lock, self.vault.transaction():
                if self.closed or self.cancel_read.is_set() or self.vault.get('secret', self.source) != saved:
                    raise SyncError('连接已变化，本次结果未保存。')
                if self._versions(saved['account_id']) != versions:
                    raise SyncError('读取期间持仓已变化，请重试。')
                report('校验通过，正在保存美元现金…' if self.scope == 'cash' else '校验通过，正在保存持仓、成本和盈亏…')
                self._check_peer_identity(saved['account_id'], parsed)
                self._save(snapshot(parsed, saved['account'], saved['account_id']))
            count = sum(h.category != 'cash' for h in parsed['holdings'])
            message = ('已更新美元现金；美股持仓及其他资产保留。' if self.scope == 'cash'
                else f'已更新 {count} 项美股持仓、成本和盈亏；现金及其他资产保留。')
            if owns_notice:
                notice.finish('success', message)
            return message
        except Exception as exc:
            if owns_notice:
                notice.finish('waiting' if isinstance(exc, DesktopWaiting) else 'error',
                    str(exc) if isinstance(exc, SyncError) else '桌面同步未完成，请返回持仓簿核对结果。')
            raise
        finally:
            with self.lock:
                self.reading = False

    def cancel(self, flow_id):
        with self.lock:
            if self.flow and secrets.compare_digest(flow_id, self.flow['id']):
                self.cancel_read.set()
                self.flow = None

    def disconnect(self):
        with self.lock, self.vault.transaction():
            self.cancel_read.set()
            self.flow = None
            self.vault.delete('secret', self.source)
            config = self.vault.get('config', self.source, {'schedule': Schedule().model_dump()})
            config['schedule']['mode'] = 'off'
            self.vault.put('config', self.source, config)
            state = self.vault.get('job', self.source, {})
            state.update(status='disconnected', next_run=None, message='桌面连接已断开，持仓历史保留。')
            self.vault.put('job', self.source, state)

    def close(self):
        with self.lock:
            self.closed = True
            self.cancel_read.set()
            self.flow = None
        if self.feedback:
            self.feedback.close()
