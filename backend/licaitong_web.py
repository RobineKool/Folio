"""LiCaiTong value snapshots, preview binding, encrypted session lifecycle."""
import hashlib
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit

from .source_errors import SyncError
from .models import Holding, Snapshot, Schedule, now
from .portfolio import save_snapshot, latest_snapshots, record_observation
from .identities import stable
from .asset_visibility import restore_scopes
from .licaitong_browser import read_account, LoginRequired
from .scheduler import next_run

SOURCE = 'licaitong_web'
NUMBER = re.compile(r'^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)\.\d{2}$')


def money(text, *, optional=False):
    if optional and text in (None, '', '计算中', '--', '—'):
        return None
    if not isinstance(text, str) or len(text) > 40 or not NUMBER.fullmatch(text):
        raise SyncError('网页金额格式变化或收益仍在计算，已停止覆盖持仓。')
    return Decimal(text.replace(',', ''))


def parse_page(data):
    url = urlsplit(data.get('url', ''))
    if (url.scheme, url.hostname, url.path) != ('https', 'www.tencentwm.com', '/web/v3/account/account.shtml'):
        raise SyncError('当前页面不是理财通官方资产页。')
    if url.port not in (None, 443) or url.username or url.password:
        raise SyncError('当前页面不是理财通官方资产页。')
    if data.get('logged_in') is not True:
        raise LoginRequired('理财通登录已失效，请重新扫码。')
    if data.get('visible') is not True:
        raise SyncError('资产区尚未完整加载，已停止覆盖持仓。')
    identity = data.get('identity', '')
    if not isinstance(identity, str) or not 1 <= len(identity) <= 100:
        raise SyncError('无法核对网页账户显示信息，请重新登录。')
    total = money(data.get('total'))
    if total < 0:
        raise SyncError('资产总额无效。')
    rows = data.get('rows')
    # Zero rows must never clear a portfolio: this page has no verified empty-state
    # contract yet. A deliberate zero balance can still be imported manually.
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise SyncError('网页未返回可核对的基金明细，空白或空仓页面不会清空原持仓。')
    holdings, returns = [], {}
    for row in rows:
        section, lines = row.get('section'), row.get('lines')
        if section not in ('coin_fund_list', 'etf_fund_list'):
            raise SyncError('发现尚未支持的保险或其他理财产品，已停止整体同步。')
        if not isinstance(lines, list) or len(lines) != 7 or any(not isinstance(x, str) for x in lines):
            raise SyncError('基金行结构变化或包含额外信息，已停止同步。')
        match = re.fullmatch(r'(.{1,150}?)\s+(\d{6})', lines[0])
        labels = ('持有资产(元)', '昨日收益(元)', '累计收益(元)') if section == 'coin_fund_list' else (
            '资产市值(元)', '昨日浮动盈亏(元)', '累计浮动盈亏(元)')
        if not match or tuple(lines[i].replace('（', '(').replace('）', ')') for i in (1, 3, 5)) != labels:
            raise SyncError('基金代码或收益标签变化，已停止同步。')
        name, code = match.groups()
        if code in returns:
            raise SyncError('基金代码重复，已停止同步，避免重复计入。')
        value, daily, cumulative = money(lines[2]), money(lines[4], optional=True), money(lines[6], optional=True)
        if value < 0:
            raise SyncError('基金市值不能为负。')
        holdings.append(Holding(symbol=code, name=name, currency='CNY', quantity=None,
            value=value, market='cn_fund', quote_approved=False,
            category='money_fund' if section == 'coin_fund_list' else 'other',
            note='理财通网页市值；份额、单位净值、净值日期和成本未知。'))
        returns[code] = {'daily_label': labels[1], 'daily': str(daily) if daily is not None else None,
                         'cumulative_label': labels[2], 'cumulative': str(cumulative) if cumulative is not None else None}
    if sum((h.value for h in holdings), Decimal(0)) != total:
        raise SyncError('基金明细与网页总资产不一致，可能仍在加载或包含其他产品。已保留原持仓。')
    return {'holdings': holdings, 'total': str(total), 'reported_returns': returns,
            'page_yesterday': str(v) if (v := money(data.get('yesterday'), optional=True)) is not None else None,
            'page_cumulative': str(v) if (v := money(data.get('cumulative'), optional=True)) is not None else None,
            'identity_hint': identity,
            'identity_hash': hashlib.sha256(('licaitong-web-display:' + identity).encode()).hexdigest()}


def snapshot(parsed, account, account_id=None, *, at=None):
    return Snapshot(source='licaitong', platform_id='licaitong', account=account,
        account_id=account_id, partition_id='holdings', connection_id=SOURCE,
        method='web', as_of=at or now(), holdings=parsed['holdings'], warnings=[
            '网页市值快照：时间为本次读取时间，平台未提供市值所属日期；不代表实时行情。',
            '份额、单位净值和成本未知；不沿用旧份额估值，不用累计收益反推成本。',
            '仅包含页面可核对的基金资产，不代表全部微信资产；在途金额以平台展示口径为准。',
        ], summary={k: parsed[k] for k in ('total', 'reported_returns', 'page_yesterday', 'page_cumulative')} |
           {'currency': 'CNY', 'fund_count': len(parsed['holdings']), 'valuation': 'web', 'timestamp_kind': 'retrieved'})


class LicaitongWeb:
    def __init__(self, vault, reader=read_account):
        self.vault, self.reader = vault, reader
        self.lock = threading.RLock()
        self.flow = None
        self.closed = False
        self.reading = False
        self.cancel_read = threading.Event()

    def _expire(self):
        if self.flow and time.monotonic() > self.flow['expires']:
            self.flow['cancel'].set()
            self.flow = None

    @property
    def busy(self):
        with self.lock:
            self._expire()
            return self.flow is not None or self.reading

    def accounts(self):
        return [{'id': a['id'], 'name': a['name']} for a in self.vault.all('account')
                if a['platform_id'] == 'licaitong' and 'holdings' in a['partitions']]

    def status(self):
        with self.lock:
            self._expire()
            saved = self.vault.get('secret', SOURCE)
            flow = self.flow
            result = {'connected': bool(saved), 'account': saved['account'] if saved else None,
                      'account_id': saved['account_id'] if saved else None, 'accounts': self.accounts(),
                      'flow': None}
            if flow:
                result['flow'] = {k: flow[k] for k in ('id', 'state', 'message', 'account')}
                if flow.get('preview'):
                    result['flow']['preview'] = flow['preview']
            return result

    def _target_version(self, account_id):
        return sorted(s['id'] for s in latest_snapshots(self.vault) if s.get('account_id') == account_id
                      and s.get('partition_id') == 'holdings')

    def start(self, account_id=None, account='微信理财通'):
        with self.lock:
            self._expire()
            if self.busy:
                raise SyncError('已有网页登录、后台读取或待确认预览，请先完成或取消。')
            if self.closed:
                raise SyncError('持仓簿正在退出。')
            accounts = self.accounts()
            if account_id:
                target = next((a for a in accounts if a['id'] == account_id), None)
                if not target:
                    raise SyncError('请选择现有的理财通基金账户。')
                target_record = self.vault.get('account', account_id)
                account = target_record.get('legacy_account') or target['name']
            else:
                if accounts:
                    raise SyncError('已有理财通账户，请选择要更新的账户，避免重复统计。')
                account = account.strip()
                if not 1 <= len(account) <= 100:
                    raise SyncError('请填写 1–100 字的账户名称。')
                account_id = stable('legacy-account', 'licaitong', account)
            flow = {'id': secrets.token_urlsafe(24), 'state': 'waiting', 'message': '正在打开独立 Edge 登录窗口…',
                    'account': account, 'account_id': account_id, 'expires': time.monotonic() + 600,
                    'cancel': threading.Event(), 'version': self._target_version(account_id)}
            self.flow = flow
            threading.Thread(target=self._login, args=(flow,), daemon=True).start()
            return self.status()

    def _login(self, flow):
        def progress(message):
            with self.lock:
                if self.flow is flow:
                    flow['message'] = message
        try:
            _, storage, parsed = self.reader(login=True, cancel=flow['cancel'], progress=progress)
            snap = snapshot(parsed, flow['account'], flow['account_id'])
            with self.lock:
                if self.flow is not flow or flow['cancel'].is_set() or self.closed:
                    return
                flow.update(state='ready', message='读取完成，请核对账户和持仓后确认。',
                    storage=storage, identity_hash=parsed['identity_hash'],
                    snapshot=snap, expires=time.monotonic() + 300,
                    preview={'snapshot': snap.model_dump(mode='json'), 'identity_hint': parsed['identity_hint'],
                             'previous_count': sum(len(s['holdings']) for s in latest_snapshots(self.vault)
                                if s.get('account_id') == flow['account_id'] and s.get('partition_id') == 'holdings')})
        except Exception as exc:
            with self.lock:
                if self.flow is flow:
                    flow.update(state='error', message=str(exc) if isinstance(exc, SyncError) else '网页登录失败，请重试。')

    def cancel(self, flow_id):
        with self.lock:
            if self.flow and secrets.compare_digest(self.flow['id'], flow_id):
                self.flow['cancel'].set()
                self.flow = None

    def confirm(self, flow_id):
        with self.lock, self.vault.transaction():
            self._expire()
            flow = self.flow
            if not flow or flow['state'] != 'ready' or not secrets.compare_digest(flow['id'], flow_id):
                raise SyncError('预览已失效，请重新扫码读取。')
            if self._target_version(flow['account_id']) != flow['version']:
                raise SyncError('该账户持仓已变化，请取消预览后重新读取。')
            snap = flow['snapshot']
            # New legacy accounts keep the same identity used by subsequent PDFs.
            if not self.vault.get('account', flow['account_id']):
                snap.account_id = None
            result = save_snapshot(self.vault, snap)
            self.vault.put('secret', SOURCE, {'storage': flow['storage'], 'identity_hash': flow['identity_hash'],
                'account': flow['account'], 'account_id': flow['account_id'], 'confirmed_at': now()})
            config = self.vault.get('config', SOURCE, {'schedule': Schedule().model_dump()})
            config['expected_account'] = flow['account']
            self.vault.put('config', SOURCE, config)
            # The confirmed preview is an explicit switch of the account's automatic source.
            mail = self.vault.get('config', 'licaitong_mail')
            if mail and mail.get('expected_account') == flow['account']:
                mail['schedule']['mode'] = 'off'
                self.vault.put('config', 'licaitong_mail', mail)
            for connection in self.vault.all('adapter_connection'):
                if connection['account_id'] == flow['account_id']:
                    connection['schedule']['mode'] = 'off'
                    connection['revision'] = secrets.token_hex(16)
                    self.vault.put('adapter_connection', connection['id'], connection)
            restore_scopes(self.vault, [self.vault.get('snapshot', result['id'])])
            record_observation(self.vault, self.vault.get('settings', 'general', {'base': 'USD'})['base'])
            self.vault.put('job', SOURCE, {'status': 'success', 'message': '网页登录与首次持仓已确认。',
                'last_success': now(), 'next_run': upcoming.isoformat() if
                    (upcoming := next_run(Schedule.model_validate(config['schedule']), datetime.now(timezone.utc))) else None})
            self.flow = None
            return {'ok': True, **result}

    def sync(self):
        with self.lock:
            if self.closed or self.busy:
                raise SyncError('持仓簿正在退出，或已有网页登录 / 读取任务。')
            saved = self.vault.get('secret', SOURCE)
            if not saved:
                raise LoginRequired('请先扫码登录理财通并确认持仓预览。')
            version = self._target_version(saved['account_id'])
            self.reading = True
            cancel = self.cancel_read = threading.Event()
        try:
            _, storage, parsed = self.reader(storage=saved['storage'], cancel=cancel)
            if not secrets.compare_digest(parsed['identity_hash'], saved['identity_hash']):
                raise LoginRequired('网页账户显示信息已变化，请重新扫码并核对账户。')
            with self.lock, self.vault.transaction():
                if self.closed or cancel.is_set() or self.vault.get('secret', SOURCE) != saved:
                    raise SyncError('登录状态已变化，本次结果未保存，请重试。')
                if self._target_version(saved['account_id']) != version:
                    raise SyncError('读取期间该账户持仓已变化，本次结果未覆盖，请重试。')
                snap = snapshot(parsed, saved['account'], saved['account_id'])
                result = save_snapshot(self.vault, snap)
                saved['storage'] = storage
                self.vault.put('secret', SOURCE, saved)
                return f'已更新 {len(snap.holdings)} 项网页市值；份额和成本未知。'
        except LoginRequired:
            with self.lock:
                if not self.closed and not cancel.is_set() and self.vault.get('secret', SOURCE) == saved:
                    self.vault.delete('secret', SOURCE)
            raise
        finally:
            with self.lock:
                self.reading = False

    def disconnect(self):
        with self.lock, self.vault.transaction():
            self.cancel_read.set()
            if self.flow:
                self.flow['cancel'].set()
                self.flow = None
            self.vault.delete('secret', SOURCE)
            config = self.vault.get('config', SOURCE, {'schedule': Schedule().model_dump()})
            config['schedule']['mode'] = 'off'
            self.vault.put('config', SOURCE, config)
            state = self.vault.get('job', SOURCE, {})
            state.update(status='disconnected', message='网页登录已断开；历史持仓保留。', next_run=None)
            self.vault.put('job', SOURCE, state)

    def close(self):
        with self.lock:
            self.closed = True
            self.cancel_read.set()
            if self.flow:
                self.flow['cancel'].set()
                self.flow = None
