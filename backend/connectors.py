"""Explicit query-only connectors. No exchange trading endpoint is present."""
import email
import hashlib
import hmac
import imaplib
import json
import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email import policy
from email.utils import parseaddr
from urllib.parse import urlencode
import httpx
from .models import Holding, Snapshot, now
from .portfolio import save_snapshot
from .usmart import parse_statement_isolated
from .mail_documents import certificate_accounts
from .adapters.legacy_mail import parse_mail_certificate
from .network import resolve_proxy, NetworkConfigError
from .source_errors import SyncError
from .reference_fx import sync_fx
from .mail_connection import identify_mail_client

D = Decimal


ALLOWED = {
    ('GET', '/api/v3/time'),
    ('GET', '/sapi/v1/account/apiRestrictions'),
    ('GET', '/api/v3/account'),
    ('GET', '/api/v3/ticker/price'),
    ('GET', '/sapi/v1/simple-earn/flexible/position'),
    ('GET', '/sapi/v1/simple-earn/locked/position'),
    ('POST', '/sapi/v1/asset/get-funding-asset'),  # POST, but a read-only query.
    ('GET', '/sapi/v1/equity/trade/history'),
    ('GET', '/sapi/v1/equity/market/quote'),
}


class Binance:
    def __init__(self, key, secret, client=None, network=None):
        self.key, self.secret = key, secret
        self.pin_network = client is None
        try:
            self.client = client if client is not None else httpx.Client(
                proxy=resolve_proxy(network), timeout=20, follow_redirects=False, trust_env=False)
        except NetworkConfigError as exc:
            raise SyncError(str(exc)) from None
        self.deadline = time.monotonic() + 180
        self._server_clock = None

    def close(self):
        self.client.close()

    def sync_clock(self):
        """Anchor Binance time to a monotonic clock; never change the OS clock."""
        started = time.monotonic()
        data = self.request('/api/v3/time', signed=False)
        received = time.monotonic()
        server_ms = data.get('serverTime') if isinstance(data, dict) else None
        if type(server_ms) is not int or not 1_000_000_000_000 <= server_ms < 10_000_000_000_000:
            raise SyncError('币安时间校准返回无效数据，未更新持仓。请稍后重试。')
        if received - started > 2:
            raise SyncError('币安时间校准延迟超过 2 秒，请检查本地代理后重试。未更新持仓。')
        # Half the round trip estimates transit; a small lag avoids ahead-of-server rejection.
        self._server_clock = (server_ms + (received - started) * 500 - 250, received)

    def request(self, path, params=None, method='GET', signed=True, _clock_retry=True):
        if time.monotonic() > self.deadline:
            raise SyncError('本次同步超过 3 分钟，已停止并保留原持仓，请稍后重试。')
        if (method, path) not in ALLOWED:
            raise SyncError('请求不在只读接口白名单内。')
        query = dict(params or {})
        if signed:
            if self._server_clock is None or time.monotonic() - self._server_clock[1] > 60:
                self.sync_clock()
            server_ms, anchored_at = self._server_clock
            query.pop('signature', None)
            query.update(timestamp=int(server_ms + (time.monotonic() - anchored_at) * 1000), recvWindow=5000)
            query['signature'] = hmac.new(self.secret.encode(), urlencode(query).encode(), hashlib.sha256).hexdigest()
        try:
            url, headers, extensions = 'https://api.binance.com' + path, {}, {}
            if signed or path.startswith('/sapi/v1/equity/market/'):
                headers['X-MBX-APIKEY'] = self.key
            if self.pin_network:
                from .adapters.network import public_target
                url, host = public_target(url)
                headers['Host'], extensions['sni_hostname'] = host, host
            with self.client.stream(method, url, params=query, headers=headers, extensions=extensions) as streamed:
                chunks, size = [], 0
                for chunk in streamed.iter_bytes():
                    size += len(chunk)
                    if size > 2 * 1024 * 1024:
                        raise SyncError('币安响应过大，未覆盖持仓。')
                    chunks.append(chunk)
                response = httpx.Response(streamed.status_code, content=b''.join(chunks))
        except httpx.ConnectTimeout:
            raise SyncError('连接币安服务器超时；请检查“币安网络连接”及本地代理是否运行。未更新持仓。') from None
        except httpx.ProxyError:
            raise SyncError('本地代理连接失败；请检查代理软件及 HTTP／混合端口。未更新持仓。') from None
        except httpx.ConnectError:
            raise SyncError('无法建立币安安全连接；请检查网络、代理端口或 TLS 证书。未更新持仓。') from None
        except httpx.TimeoutException:
            raise SyncError('等待币安响应超时，请稍后重试。未更新持仓。') from None
        except httpx.HTTPError:
            raise SyncError('币安网络请求中断，请检查网络与代理后重试。未更新持仓。') from None
        # Never expose remote messages, signed URLs, headers or exception text.
        try:
            value = response.json()
        except ValueError:
            value = None
        code = value.get('code') if isinstance(value, dict) else None
        if signed and code == -1021 and _clock_retry:
            self.sync_clock()
            return self.request(path, params, method, signed=True, _clock_retry=False)
        errors = {
            -1021: '自动校准币安时间并重试后仍有时间偏差，请检查代理延迟及 Windows 电脑时间后重试。',
            -1022: '签名校验失败，请核对 API Key 与 Secret 是否来自同一把 HMAC 密钥。',
            -2014: 'API Key 格式无效，请重新复制完整密钥。',
            -2015: 'API Key、IP 白名单或读取权限校验失败；请核对密钥状态及实际网络出口，不要开启交易权限。',
            -1003: '请求过于频繁，请等待限流解除后重试。',
        }
        if isinstance(code, int) and code < 0:
            raise SyncError(f'币安错误 {code}：' + errors.get(code, '接口暂不可用，请核对账户对该查询接口的支持情况。') + ' 未更新持仓。')
        if response.status_code != 200:
            reason = {403: '请求被服务端拒绝，请检查网络或联系币安支持。',
                      451: '当前访问受服务地区限制，请联系币安支持确认账户及所在地的可用服务。',
                      429: '请求过于频繁，请稍后重试。',
                      418: '当前出口暂被限流，请等待后重试。'}.get(response.status_code, '服务暂不可用，请稍后重试。')
            raise SyncError(f'币安请求失败（HTTP {response.status_code}）：{reason} 未更新持仓。')
        if value is None:
            raise SyncError('币安未返回有效数据，请检查代理连接或稍后重试。未更新持仓。')
        return value

    def check_permissions(self):
        flags = self.request('/sapi/v1/account/apiRestrictions')
        if flags.get('enableReading') is not True:
            raise SyncError('未验证到读取权限。')
        dangerous = [k for k, v in flags.items() if k.startswith('enable') and k not in ('enableReading',) and v is True]
        # Optional features evolve: unknown enabled permissions are rejected conservatively.
        if dangerous:
            raise SyncError('此 API Key 带有读取以外的权限，请关闭交易、划转、提现等权限后重试。')

    def pages(self, path):
        rows = []
        for page in range(1, 101):
            data = self.request(path, {'current': page, 'size': 100})
            if 'rows' not in data or 'total' not in data:
                raise SyncError('理财返回结构变化，未覆盖已有数据。')
            batch = data['rows']
            rows.extend(batch)
            if len(rows) >= int(data['total']):
                return rows
            if not batch:
                break
        raise SyncError('理财分页未完整获取，未覆盖已有数据。')

    def prices(self):
        data = self.request('/api/v3/ticker/price', signed=False)
        prices = {r['symbol']: D(r['price']) for r in data}
        try:
            # Fetch an actual stablecoin-to-USD rate, never assume a 1:1 peg.
            r = self.client.get('https://api.coinbase.com/v2/prices/USDT-USD/spot')
            r.raise_for_status()
            quote = r.json()['data']
            if quote['currency'] != 'USD':
                raise ValueError()
            usd = D(quote['amount'])
            if not usd.is_finite() or usd <= 0:
                raise ValueError()
        except Exception:
            return prices, None
        return prices, usd

    def crypto(self, source, package=None):
        if package is None:
            from .legacy_connectors import LegacyConnectorRetired
            raise LegacyConnectorRetired()
        from .adapters.official import crypto_snapshot
        self.check_permissions()
        data = {'service': source.removeprefix('binance_'), 'as_of': now()}
        if source == 'binance_spot':
            data['account'] = self.request('/api/v3/account')
        elif source == 'binance_earn':
            data['flexible'] = self.pages('/sapi/v1/simple-earn/flexible/position')
            data['locked'] = self.pages('/sapi/v1/simple-earn/locked/position')
        elif source == 'binance_funding':
            data['funding'] = self.request('/sapi/v1/asset/get-funding-asset', method='POST')
        else:
            raise SyncError('未知币安账户。')
        return crypto_snapshot(package, data, self.prices(), hashlib.sha256(self.key.encode()).hexdigest())

    def stocks(self, baseline):
        self.check_permissions()
        start = datetime.fromisoformat(baseline['as_of'])
        finish = datetime.now(timezone.utc)
        if finish - start > timedelta(days=366) or start > finish:
            raise SyncError('美股基线必须在最近一年内且不晚于当前时间。请录入并确认新的实际持仓。')
        cursor, fills = start, {}
        while cursor < finish:
            end = min(cursor + timedelta(days=7), finish)
            for page in range(1, 101):
                result = self.request('/sapi/v1/equity/trade/history', {'startTime': int(cursor.timestamp() * 1000), 'endTime': int(end.timestamp() * 1000), 'current': page, 'size': 100})
                result = result.get('data', result)
                if not isinstance(result, dict) or 'rows' not in result or 'total' not in result:
                    raise SyncError('美股成交返回结构变化，已停止更新。')
                for row in result['rows']:
                    ident = row['executionId']
                    if ident not in fills or row.get('updatedAt', 0) > fills[ident].get('updatedAt', 0):
                        fills[ident] = row
                if page * 100 >= int(result['total']):
                    break
                if not result['rows']:
                    raise SyncError('美股分页不完整。')
            else:
                raise SyncError('美股成交过多，需要更新基线。')
            cursor = end
        positions = reconstruct_stocks(baseline['holdings'], list(fills.values()), int(start.timestamp() * 1000))
        timestamp = now()
        for row in positions:
            row.price, row.value, row.price_as_of = None, None, None
            try:
                quote = self.request('/sapi/v1/equity/market/quote', {'symbol': row.symbol}, signed=False)
                quote = quote.get('data', quote)
                bid, ask = D(quote['bidPrice']), D(quote['askPrice'])
                if bid > 0 and ask >= bid:
                    row.price = (bid + ask) / 2
                    row.value = row.quantity * row.price
                    row.price_as_of = timestamp
            except (SyncError, KeyError, TypeError, ArithmeticError):
                pass
        return Snapshot(source='binance_stocks', account='币安真实美股', as_of=timestamp, holdings=positions, method='reconstructed', warnings=['由人工确认基线及其后成交推算；拆股、转仓等公司行动需要重新核对。报价采用买卖中间价，仅供估值。', '成交后成本暂置空，避免遗漏股票交易费用。'], summary={'baseline_as_of': baseline['as_of'], 'fills': len(fills)})


def reconstruct_stocks(baseline, fills, after_ms):
    positions = {r['symbol']: Holding.model_validate(r) for r in baseline}
    unique = {}
    for row in fills:
        if row['executionId'] not in unique or row.get('updatedAt', 0) > unique[row['executionId']].get('updatedAt', 0):
            unique[row['executionId']] = row
    for fill in sorted(unique.values(), key=lambda r: (int(r['executionAt']), str(r['executionId']))):
        # Baseline is a point-in-time close; executions at/before it already belong to it.
        if int(fill['executionAt']) <= after_ms:
            continue
        symbol = fill['symbol']
        if symbol not in positions:
            positions[symbol] = Holding(symbol=symbol, name=symbol, category='stock', risk='high', currency='USD', quantity=0)
        position = positions[symbol]
        qty = D(str(fill['qty']))
        if qty <= 0 or fill['side'] not in ('BUY', 'SELL'):
            raise SyncError('无法识别的美股成交方向或数量。')
        position.quantity += qty if fill['side'] == 'BUY' else -qty
        if position.quantity < 0:
            raise SyncError('美股推算出现负持仓，基线或成交记录不完整，需要人工核对。')
        position.cost = None  # This history endpoint does not establish all per-order fees.
    return [row for row in positions.values() if row.quantity > 0]


def sync_mail(vault, config, secret, handler=None):
    certificate = config.get('document_kind') == 'licaitong'
    if not all(config.get(k) for k in ('username', 'sender', 'subject', 'expected_account')) or not secret.get('auth_code') or (handler is None and not certificate and not secret.get('pdf_password')):
        raise SyncError('请填写投资邮箱、发件人、主题关键词、已验证账户和邮箱授权码；盈立结单还需要 PDF 密码。')
    if certificate and config['expected_account'] not in certificate_accounts(vault):
        raise SyncError('请先手动导入一份理财通资产证明以验证账户。')
    password = secret.get('licaitong_pdf_password', '') if certificate else secret.get('pdf_password', '')
    label = '资产证明' if certificate else '结单'
    host = config.get('host', 'imap.qq.com')
    # Constrain credential destinations. Add providers only with their verified IMAP host.
    if host == 'outlook.office365.com':
        raise SyncError('Outlook 需要微软授权登录，请在连接设置中选择 Outlook / Microsoft。')
    if host not in ('imap.qq.com', 'imap.163.com', 'imap.126.com', 'imap.gmail.com'):
        raise SyncError('不支持此 IMAP 主机。')
    mailbox = None
    deadline = time.monotonic() + 180
    imported, examined, matched = 0, 0, 0
    try:
        mailbox = imaplib.IMAP4_SSL(host, 993, ssl_context=ssl.create_default_context(), timeout=25)
        mailbox.login(config['username'], secret['auth_code'])
        identify_mail_client(mailbox)
        typ, response = mailbox.select('INBOX', readonly=True)
        if typ != 'OK':
            if any(b'Unsafe Login' in part for part in response if isinstance(part, bytes)):
                raise SyncError('邮箱拒绝第三方客户端访问（Unsafe Login）。请在邮箱网页端检查 IMAP 服务与安全验证，再重试。')
            raise SyncError('无法只读打开收件箱。')
        validity = (mailbox.response('UIDVALIDITY')[1] or [b''])[0].decode()
        fingerprint = hashlib.sha256(json.dumps([host, config['username'].strip().casefold(), config['sender'].strip().casefold(), config['subject'], config['expected_account'], config.get('document_kind', 'usmart')]).encode()).hexdigest()
        state = vault.get('mail_state', fingerprint, {})
        last = int(state.get('uid', 0)) if state.get('validity') == validity else 0
        # On first use, inspect 45 days; thereafter use UID cursor and always keep originals.
        criteria = f'UID {last + 1}:*' if last else 'SINCE ' + (datetime.now() - timedelta(days=45)).strftime('%d-%b-%Y')
        typ, result = mailbox.uid('search', None, criteria)
        if typ != 'OK':
            raise SyncError('收件箱搜索失败。')
        uids = [x for x in result[0].split() if int(x) > last][:50]
        for uid in uids:
            if time.monotonic() > deadline:
                raise SyncError('本次邮件检查达到 3 分钟，下次从已完成的位置继续。')
            typ, result = mailbox.uid('fetch', uid, '(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])')
            tuples = [x for x in result if isinstance(x, tuple)]
            if typ != 'OK' or not tuples:
                raise SyncError('邮件头读取失败。')
            header = email.message_from_bytes(tuples[0][1], policy=policy.default)
            sender = parseaddr(str(header.get('From', '')))[1].casefold()
            subject = str(header.get('Subject', ''))
            if sender == config['sender'].strip().casefold() and config['subject'] in subject:
                matched += 1
                if handler:
                    handler.begin('mail_state', fingerprint, {'validity': validity, 'uid': int(uid)})
                size_match = re.search(rb'RFC822.SIZE (\d+)', tuples[0][0])
                if not size_match or int(size_match[1]) > 18 * 1024 * 1024:
                    raise SyncError('匹配的邮件附件过大，需人工导入。')
                typ, result = mailbox.uid('fetch', uid, '(BODY.PEEK[])')
                raw = next((x[1] for x in result if isinstance(x, tuple)), None)
                if typ != 'OK' or raw is None:
                    raise SyncError('结单邮件读取失败。')
                msg = email.message_from_bytes(raw, policy=policy.default)
                snapshots = []
                for part in msg.walk():
                    if part.get_content_type() == 'application/pdf' or str(part.get_filename() or '').lower().endswith('.pdf'):
                        data = part.get_payload(decode=True)
                        if data:
                            if len(data) > 12 * 1024 * 1024:
                                raise SyncError('PDF 附件超过 12 MB，请人工核对。')
                            snap = handler.parse(data, password) if handler else (parse_mail_certificate(vault, data, password, config) if certificate else parse_statement_isolated(data, password))
                            if handler is None and not certificate and snap.account != config['expected_account']:
                                raise SyncError('结单账户与预先验证的盈立账户不一致，已停止自动导入。')
                            snapshots.append(snap)
                if not snapshots:
                    raise SyncError('匹配邮件未发现原始 PDF 附件，请核对 QQ 转发规则是否保留附件。')
                # Do not save any attachment until every PDF in this message validates.
                with vault.transaction():
                    imported += sum(int(not (handler.save(snap) if handler else save_snapshot(vault, snap))['duplicate']) for snap in snapshots)
                    vault.put('mail_state', fingerprint, {'validity': validity, 'uid': int(uid)})
                    if handler:
                        handler.finish()
            examined += 1
            vault.put('mail_state', fingerprint, {'validity': validity, 'uid': int(uid)})
        return f'检查 {examined} 封邮件，匹配 {matched} 封，新增 {imported} 份{label}；重复附件已忽略。'
    except (imaplib.IMAP4.error, OSError, TimeoutError):
        raise SyncError('邮箱连接或验证失败；请检查独立邮箱的 IMAP 开关、授权码与网络。') from None
    finally:
        if mailbox:
            try:
                mailbox.logout()
            except Exception:
                pass
