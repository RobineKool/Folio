"""Historical test oracle for pre-connector reports, replayed with synthetic inputs."""
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal,localcontext
from backend.source_errors import SyncError
from backend.models import now
from backend.legacy_portfolio import BINANCE_EARN_RECEIPTS
from backend.connector_v3.migration_binance_costs import (Basis,CostReport,Flow,ReviewRow,SOURCES,basis_key,applied_costs)

D = Decimal
DAY = 86400000


def dedupe(rows):
    seen = {}
    for row in rows:
        event = Flow.model_validate(row)
        if event.id in seen and seen[event.id] != event:
            raise SyncError('同一流水编号出现冲突，成本核对已停止。')
        seen[event.id] = event
    return sorted(seen.values(), key=lambda e: (e.time, e.id))


def paged(client, path, params, style='rows'):
    result, expected, pages_seen = [], None, set()
    for page in range(1, 101):
        query = {**params, **({'current': page, 'size': 100} if style == 'rows' else {'offset': (page - 1) * 1000, 'limit': 1000})}
        data = client.request(path, query)
        if style == 'rows':
            if not isinstance(data, dict) or not isinstance(data.get('rows'), list) or type(data.get('total')) is not int:
                raise SyncError('收益流水结构变化，成本未更新。')
            batch = data['rows']
            if expected is not None and expected != data['total']:
                raise SyncError('流水分页期间记录数量变化，请重新核对。')
            expected = data['total']
        else:
            if not isinstance(data, list):
                raise SyncError('出入金流水结构变化，成本未更新。')
            batch = data
        fingerprint = json.dumps(batch, sort_keys=True, separators=(',', ':'))
        if batch and fingerprint in pages_seen:
            raise SyncError('接口重复返回同一页流水，成本核对已停止。')
        pages_seen.add(fingerprint)
        result.extend(batch)
        if style == 'rows' and len(result) == expected or style != 'rows' and len(batch) < 1000:
            return result
        if not batch or style == 'rows' and len(result) > expected:
            break
    raise SyncError('流水分页不完整或超过安全上限，成本未更新。')


def convert_rows(client, start, end, depth=0):
    data = client.request('/sapi/v1/convert/tradeFlow', {'startTime': start, 'endTime': end, 'limit': 1000})
    if not isinstance(data, dict) or not isinstance(data.get('list'), list) or type(data.get('moreData')) is not bool:
        raise SyncError('闪兑流水结构变化，成本未更新。')
    if data['moreData']:
        if depth >= 20 or start >= end:
            raise SyncError('闪兑流水过多，成本未更新。')
        midpoint = (start + end) // 2
        return convert_rows(client, start, midpoint, depth + 1) + convert_rows(client, midpoint + 1, end, depth + 1)
    return data['list']


def collect(client, assets, start, end, quotes):
    flows = []
    pairs = sorted(asset + 'USDT' for asset in assets if asset != 'USDT' and asset + 'USDT' in quotes)
    if len(pairs) > 30:
        raise SyncError('需要查询的交易对超过 30 个，请缩小账户范围后核对。')
    for pair in pairs:
        cursor = 0
        for _ in range(100):
            rows = client.request('/api/v3/myTrades', {'symbol': pair, 'fromId': cursor, 'limit': 1000})
            if not isinstance(rows, list):
                raise SyncError('成交流水结构变化。')
            for row in rows:
                if row['symbol'] != pair or type(row['isBuyer']) is not bool or int(row['id']) < cursor:
                    raise SyncError('成交分页或交易对不一致，成本核对已停止。')
                if start <= int(row['time']) <= end:
                    flows.append(Flow(id='trade:' + pair + ':' + str(row['id']), time=row['time'], asset=pair[:-4], kind='buy' if row['isBuyer'] else 'sell', quantity=row['qty'], amount=row['quoteQty'], fee=row['commission'], fee_asset=row['commissionAsset']))
            if len(rows) < 1000:
                break
            next_cursor = max(int(r['id']) for r in rows) + 1
            if next_cursor <= cursor:
                raise SyncError('成交分页游标未前进。')
            cursor = next_cursor
        else:
            raise SyncError('成交记录超过安全上限，成本核对已停止。')
    # Inclusive API windows are disjoint, so daily rewards are counted once.
    cursor = start
    while cursor <= end:
        stop = min(cursor + 29 * DAY - 1, end)
        window = {'startTime': cursor, 'endTime': stop}
        for product in ('flexible', 'locked'):
            params = {**window, **({'type': 'ALL'} if product == 'flexible' else {})}
            rows = paged(client, '/sapi/v1/simple-earn/' + product + '/history/rewardsRecord', params)
            for index, row in enumerate(rows):
                amount = row['rewards'] if product == 'flexible' else row['amount']
                # Reward APIs have no universal ID. Keep repeated rows within a page
                # (they may be distinct subscriptions); a repeated page cannot silently pass totals.
                raw_id = json.dumps(row, sort_keys=True, separators=(',', ':'))
                ident = hashlib.sha256((product + str(cursor) + str(index) + raw_id).encode()).hexdigest()
                flows.append(Flow(id='reward:' + product + ':' + ident, time=row['time'], asset=row['asset'], kind='reward', quantity=amount, note='Simple Earn ' + product))
        for row in convert_rows(client, cursor, stop):
            if row['orderStatus'] != 'SUCCESS':
                continue
            left, right = row['fromAsset'], row['toAsset']
            if left == 'USDT':
                flows.append(Flow(id='convert:' + str(row['orderId']), time=row['createTime'], asset=right, kind='buy', quantity=row['toAmount'], amount=row['fromAmount'], note='闪兑实际支付 / 收到金额'))
            elif right == 'USDT':
                flows.append(Flow(id='convert:' + str(row['orderId']), time=row['createTime'], asset=left, kind='sell', quantity=row['fromAmount'], amount=row['toAmount']))
            else:
                for asset in (left, right):
                    flows.append(Flow(id='convert:' + str(row['orderId']) + ':' + asset, time=row['createTime'], asset=asset, kind='unsupported', quantity=0, note='非 USDT 闪兑需要补充换出资产的成本。'))
        cursor = stop + 1
    for row in paged(client, '/sapi/v1/capital/deposit/hisrec', {'startTime': start, 'endTime': end}, 'list'):
        if row['status'] in (1, 6):
            flows.append(Flow(id='deposit:' + str(row['id']), time=row['insertTime'], asset=row['coin'], kind='deposit', quantity=row['amount'], note='转入币的购入成本不在本平台流水内。'))
    for row in paged(client, '/sapi/v1/capital/withdraw/history', {'startTime': start, 'endTime': end}, 'list'):
        if row['status'] in (0, 2, 4, 6):
            stamp = int(datetime.fromisoformat(row['applyTime']).replace(tzinfo=timezone.utc).timestamp() * 1000)
            flows.append(Flow(id='withdraw:' + str(row['id']), time=stamp, asset=row['coin'], kind='withdraw', quantity=row['amount'], fee=row['transactionFee'], fee_asset=row['coin'], note='含提现或处理中的划出，需核对费用扣除及转出成本。'))
    events = dedupe(flows)
    if any(e.time < start or e.time > end for e in events):
        raise SyncError('接口返回查询区间外流水，成本未更新。')
    return events, pairs


def _core_event(event):
    """Legacy source labels are translated here, never in the shared engine."""
    from backend.pooled_costs import Flow as CashFlow
    fees=([{'asset':event.fee_asset,'quantity':format(event.fee,'f')}] if event.fee_asset else None) if event.fee else []
    return CashFlow(id=event.id,time=event.time,asset=event.asset,kind=event.kind,
        quantity=format(event.quantity,'f'),amount=format(event.amount,'f'),fees=fees,
        reward_group=('flexible' if event.id.startswith('reward:flexible:') else 'other') if event.kind=='reward' else None)


def _core_basis(asset,basis):
    if basis is None:return None
    from backend.pooled_costs import Basis as CashBasis
    return CashBasis(asset=asset,quote_asset='USDT',quantity=format(D(basis['quantity']),'f'),
        cost=format(D(basis['cost']),'f'),through=basis['through'],
        counters={key:format(D(value),'f') for key,value in basis.get('flexible_rewards',{}).items()})


def _legacy_computation(row,events,basis):
    messages={
        'ambiguous_order':'同一毫秒有买入及卖出，跨接口成交先后无法确认。',
        'cross_asset_fee':'该币种用于支付其他标的手续费，需要核对成本结转。',
        'unexplained_flow':'存在未支持的资产变动。',
        'unknown_fee':'手续费币种或金额未知，成本核对已停止。',
        'foreign_fee':'手续费使用第三种币支付，缺少其 USDT 成本依据。',
        'unknown_amount':'成交支付或收到金额未知，成本核对已停止。',
        'invalid_trade':'买入数量或支付金额无效。',
        'missing_opening':'卖出前缺少期初持仓成本。',
        'settlement_asset':'USDT 是结算币，本金需按实际入金与兑换成本单独核对。',
        'quantity_gap':'流水推算数量与三钱包合计不一致；可能缺期初、其他交易对或尚未入账的 Earn 收益。',
        'expired_basis':'成本基线已超过 89 天流水窗口，需重新核对。'}
    indexed={event.id:event for event in events};problems=[]
    for issue in row.issues:
        event=indexed.get(issue.event)
        problems.append(event.note if issue.code=='unexplained_flow' and event and event.note else messages[issue.code])
    fees=dict(row.fees)
    # The legacy DTO permits an empty fee currency. Keep it explicitly unknown
    # and blocked in the shared engine; preserve the old review's visible fee.
    for event in events:
        if (event.time>(basis['through'] if basis else -1) and event.asset==row.asset and
                event.kind in ('buy','sell','reward') and event.fee>0 and not event.fee_asset):
            fees['']=str(D(fees.get('',0))+event.fee)
    return {'asset':row.asset,'quantity':row.quantity,'reconstructed_quantity':row.accounted_quantity,
        'candidate_cost':row.candidate_cost,'currency':row.quote_asset,'trades':row.trades,'rewards':row.rewards,'fees':fees,
        'reason':'；'.join(problem.rstrip('。；') for problem in dict.fromkeys(problems))+'。' if problems else
            ('已确认基线后的已覆盖流水对平。' if basis else '当前查询范围内数量对平，首次应用前需确认交易范围完整。'),
        'continued':row.continued}


def reconstruct(asset,closing,events,basis=None):
    """Compatibility boundary; all arithmetic now uses the platform-neutral core."""
    from backend.pooled_costs import reconstruct as cash_reconstruct
    try:
        result=cash_reconstruct(asset,format(D(closing),'f'),[_core_event(event) for event in events],
            _core_basis(asset,basis),quote_asset='USDT')
        return _legacy_computation(result,events,basis)
    except ValueError:raise SyncError('流水或成本基线不符合已知金额契约，成本未更新。') from None


def with_reward_checkpoint(asset,events,basis,meters,end):
    from backend.pooled_costs import with_counter_checkpoint
    try:
        selected,used=with_counter_checkpoint(asset,[_core_event(event) for event in events],_core_basis(asset,basis),
            {key:format(D(value),'f') for key,value in meters.items()},end,reward_group='flexible',quote_asset='USDT')
    except ValueError:raise SyncError('收益计数器或成本基线不完整，成本未更新。') from None
    if not used:return events,False
    indexed={event.id:event for event in events};result=[]
    for event in selected:
        result.append(indexed[event.id] if event.id in indexed else Flow(id='checkpoint:'+asset,asset=asset,time=end,
            kind='reward',quantity=event.quantity,note='相同 Earn 产品累计收益增量；期间无转出或卖出' if basis else
                'Earn 累计收益；首次零期初及覆盖范围仍需确认'))
    return dedupe(result),True


def sync_costs(vault, client):
    from backend.portfolio import save_snapshot
    client.check_permissions()
    connection = hashlib.sha256(client.key.encode()).hexdigest()
    # All three balances are refreshed as one review. LD receipts and EQ stocks
    # never enter this pooled crypto cost ledger.
    snapshots = [client.crypto(source) for source in SOURCES]
    meters = next(s.summary.get('flexible_reward_meters', {}) for s in snapshots if s.source == 'binance_earn')
    amounts = defaultdict(D)
    with localcontext() as quantities:
        quantities.prec=160
        for snap in snapshots:
            for h in snap.holdings:
                if h.symbol not in BINANCE_EARN_RECEIPTS and not h.symbol.startswith('EQ_'):
                    amounts[h.symbol] += h.quantity
    end = int(min(s.as_of.timestamp() for s in snapshots) * 1000)
    start = end - 89 * DAY
    bases = {asset: vault.get('cost_binance_basis', basis_key(connection, asset)) for asset in amounts}
    quotes, _ = client.prices()
    events, pairs = collect(client, amounts, start, end, quotes)
    from backend.pooled_costs import review as review_cash_costs
    normalized=[_core_event(event) for event in events]
    rows = []
    for asset, quantity in sorted(amounts.items()):
        try:
            outcome=review_cash_costs(asset,format(quantity,'f'),normalized,_core_basis(asset,bases[asset]),
                {key:format(D(value),'f') for key,value in meters.get(asset,{}).items()},
                {'start':start,'end':end},reward_group='flexible',quote_asset='USDT')
        except ValueError:raise SyncError('流水、收益计数器或成本基线不完整，成本未更新。') from None
        row=_legacy_computation(outcome.computation,events,bases[asset])
        active=bool(bases[asset] and not outcome.basis_expired)
        row['reward_evidence'] = ('同产品累计收益增量（期间无卖出或转出）' if active else 'Earn 累计收益（待确认零期初及覆盖范围）') if outcome.used_counter else '已入账收益流水'
        rows.append(row)
    with vault.transaction():
        if any(vault.get('cost_binance_basis', basis_key(connection, asset)) != bases[asset] for asset in amounts):
            raise SyncError('计算期间成本基线已变更，请重新核对；本次未更新。')
        ids = [save_snapshot(vault, s)['id'] for s in snapshots]
        report = {'id': hashlib.sha256((now() + connection).encode()).hexdigest(), 'connection': connection,
                  'start': start, 'through': end, 'at': now(), 'snapshot_ids': ids, 'pairs': pairs,
                  'rows': rows, 'flows': [e.model_dump(mode='json') for e in events]}
        report['flexible_reward_meters'] = meters
        vault.put('cost_report', 'binance', report)
        for row in rows:
            if row['continued']:
                store_basis(vault, report, row['asset'], row['candidate_cost'], 'continued')
    return f'已核对 {len(events)} 条流水、{len(rows)} 种资产；{sum(r["continued"] for r in rows)} 项成本已续算。首次基线与缺口请在盈亏分析中核对。'


def store_basis(vault, report, asset, cost, origin):
    row = next(r for r in report['rows'] if r['asset'] == asset)
    basis = Basis(connection=report['connection'], asset=asset, quantity=row['quantity'], cost=cost,
                  through=report['through'], snapshot_ids=report['snapshot_ids'], origin=origin,
                  flexible_rewards=report.get('flexible_reward_meters', {}).get(asset, {}), at=now()).model_dump(mode='json')
    key = basis_key(report['connection'], asset)
    previous = vault.get('cost_binance_basis', key)
    if vault.get('cost_report_history', report['id']) is None:
        history = {k: v for k, v in report.items() if k not in ('stale', 'flow_count')}
        if origin == 'continued':
            # Preserve incremental evidence without duplicating 89 days of rewards
            # on every scheduled run. Original baseline reports remain available.
            checkpoints = [b['through'] for b in vault.all('cost_binance_basis') if b['connection'] == report['connection']]
            if checkpoints:
                history['flows_since'] = min(checkpoints)
                history['flows'] = [e for e in report['flows'] if e['time'] > history['flows_since']]
        vault.put('cost_report_history', report['id'], history)
    vault.put('cost_basis_history', report['id'] + ':' + asset, {'previous': previous, 'next': basis})
    vault.put('cost_binance_basis', key, basis)
