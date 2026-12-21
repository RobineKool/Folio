import hashlib
from datetime import datetime, timezone
from decimal import Decimal
from .models import Snapshot, now
from . import legacy_portfolio as legacy
from .reported_returns import summarize_reported_returns, connector_provenance
from .profit import resolve_profit, apply_manual_cost
from .identities import bind_snapshot, current_key, account_name, partition_label
from .instruments import identify, default_risk, EXPOSURES, LIQUIDITY

D = Decimal


def save_snapshot(vault, snap: Snapshot):
    record = snap.model_dump(mode='json')
    legacy_holdings = [{k: v for k, v in h.items() if k not in ('market', 'quote_approved')} for h in record['holdings']]
    digest = snap.source_hash or hashlib.sha256((snap.source + snap.account + snap.as_of.isoformat() + str(legacy_holdings)).encode()).hexdigest()
    key = hashlib.sha256((snap.source + snap.account + digest).encode()).hexdigest()
    if snap.account_id:
        key = hashlib.sha256((snap.account_id + ':' + snap.partition_id + ':' + digest).encode()).hexdigest()
    with vault.transaction():
        if not vault.get('meta', 'indexed'):
            latest_snapshots(vault)
        from .statement_costs import save_evidence
        if vault.get('snapshot', key):
            return {'id': key, 'duplicate': True}
        if snap.account_id and snap.source_hash:
            previous = next((s for s in vault.all('snapshot') if s.get('account_id') == snap.account_id
                             and s.get('partition_id', 'holdings') == snap.partition_id and s.get('source_hash') == snap.source_hash), None)
            if previous:
                return {'id': previous['id'], 'duplicate': True}
        save_evidence(vault, snap, key)
        record['id'] = key
        bind_snapshot(vault, record)
        vault.put('snapshot', key, record)
        pointer = current_key(record)
        previous = vault.get('current', pointer)
        if snap.supersedes:
            vault.delete('meta', 'indexed')
            latest_snapshots(vault)
        elif previous is None or (datetime.fromisoformat(record['as_of']), datetime.fromisoformat(record['fetched_at'])) >= (datetime.fromisoformat(previous['as_of']), datetime.fromisoformat(previous['fetched_at'])):
            vault.put('current', pointer, record)
    return {'id': key, 'duplicate': False}


def latest_snapshots(vault,*,include_empty=False):
    with vault.transaction():
        from .connector_v3.coverage import current_view
        return current_view(_latest_snapshots(vault),keep_empty=include_empty)


def _latest_snapshots(vault):
    if vault.get('meta', 'indexed'):
        return vault.all('current')
    latest = select_latest_snapshots(vault.all('snapshot'))
    with vault.transaction():
        for row in vault.db.execute("SELECT id FROM records WHERE kind='current'").fetchall():
            vault.delete('current', row[0])
        for snap in latest:
            vault.put('current', current_key(snap), snap)
        vault.put('meta', 'indexed', True)
    return latest


def select_latest_snapshots(records):
    """Select raw account/partition heads, also used by removal previews."""
    latest = {}
    superseded = {s.get('supersedes') for s in records if s.get('supersedes')}
    for snap in records:
        if snap['id'] in superseded or snap.get('summary',{}).get('migration_archive_only'):
            continue
        key = current_key(snap)
        if key not in latest or (datetime.fromisoformat(snap['as_of']), datetime.fromisoformat(snap['fetched_at'])) > (datetime.fromisoformat(latest[key]['as_of']), datetime.fromisoformat(latest[key]['fetched_at'])):
            latest[key] = snap
    return list(latest.values())


def holding_id(snap, holding):
    key=holding.get('market','')+':'+holding['symbol']
    preserved=snap.get('summary',{}).get('holding_ids',{}).get(key)
    if preserved:return preserved
    if snap.get('legacy_identity'):
        source, account = snap['legacy_identity']
        original_market = snap.get('legacy_markets', {}).get(holding['symbol'])
        market = holding.get('market') or identify(source, holding)['market']
        if original_market is None or original_market == market:
            return hashlib.sha256(f"{source}:{account}:{holding['symbol']}".encode()).hexdigest()[:24]
    if snap.get('account_id'):
        partition = 'holdings' if legacy.is_desktop(snap) else snap.get('partition_id', 'holdings')
        from .connector_v3.coverage import managed
        if managed(snap):
            partition=snap.get('summary',{}).get('identity_partition',partition)
        return hashlib.sha256(f"{snap['account_id']}:{partition}:{holding.get('market', '')}:{holding['symbol']}".encode()).hexdigest()[:24]
    return hashlib.sha256(f"{snap['source']}:{snap['account']}:{holding['symbol']}".encode()).hexdigest()[:24]


def dashboard(vault, base='USD', include_estimates=None):
    manifests = {p['id']: p['manifest'] for p in vault.all('connector_package')}
    fx = vault.get('settings', 'fx', {'rates': {}, 'as_of': None})
    rates = {k: D(v) for k, v in fx['rates'].items()}
    rates['EUR'] = D(1)

    def convert(amount, currency):
        if amount is None:
            return None
        if currency == base:
            return D(str(amount))
        if currency in rates and base in rates:
            return D(str(amount)) / rates[currency] * rates[base]
        return None

    from .asset_visibility import visible_snapshots
    original_snapshots = latest_snapshots(vault,include_empty=True)
    from .connector_v3.coverage import managed
    snapshots = visible_snapshots(vault, [s for s in original_snapshots if not managed(s) or s['holdings'] or s.get('liabilities')])
    from .connector_v3.representations import declaration as receipt_declaration,match as match_representation
    from .tags import read_catalog, public_catalog, tag_index
    taxonomy = read_catalog(vault)
    custom_tags = tag_index(taxonomy)
    from .statement_costs import statement_costs
    statement_basis = statement_costs(vault)
    archive = legacy.Archive(vault, original_snapshots)
    from .connector_v3.cost_pools import applied_costs as pooled_costs
    connector_basis=pooled_costs(vault,original_snapshots)
    if include_estimates is None:
        include_estimates = vault.get('settings', 'market', {}).get('include_estimates', True)
    estimated_value, estimated_count, excluded_count = D(0), 0, 0
    holdings, debts, gross, missing = [], D(0), D(0), 0
    known_value, pnl, noncash_value = D(0), D(0), D(0)
    known_cost_count = 0
    effective_pnl, effective_value, effective_basis = D(0), D(0), D(0)
    effective_count, effective_basis_count, reference_count = 0, 0, 0
    for snap in snapshots:
        source_metadata = snap.get('summary', {})
        connector_source = source_metadata.get('valuation') == 'source' and (
            ((snap.get('adapter') or {}).get('protocol') == 3 and snap['method'] == 'connector')
            or source_metadata.get('migrated_coverage'))
        source_value = connector_source or legacy.has_source_value(snap)
        for h0 in snap['holdings']:
            h = {**h0}
            receipt_match = archive.receipt(snap, h0)
            representation = receipt_declaration(snap,h0)
            if representation:receipt_match=match_representation(snap,h0,snapshots)
            identity = holding_id(snap, h)
            override = vault.get('override', identity, {})
            manual_profit = vault.get('pnl_override', identity)
            # Cost is tied to this snapshot; a later trade invalidates a manually entered cost.
            for field in ('risk', 'category'):
                if field in override:
                    h[field] = override[field]
            if override.get('snapshot_id') == snap['id'] and 'cost' in override:
                h['cost'] = override['cost']
            h['cost_source'] = ('manual' if override.get('snapshot_id') == snap['id'] and 'cost' in override else 'imported') if h['cost'] is not None else 'unknown'
            h['cost_note'] = '缺少成本依据。' if h['cost'] is None else '当前持仓的剩余总成本。'
            h['cost_currency'] = h['currency']
            h.update(statement_basis.get((snap['id'],h.get('market',''),h['symbol'],h['currency']), {}))
            h.update(archive.basis.get((snap['id'], h['symbol']), {}))
            h.update(connector_basis.get((snap['id'],h.get('market',''),h['symbol']),{}))
            if override.get('snapshot_id') == snap['id'] and 'cost' in override:
                h.update(cost=override['cost'], cost_currency=h['currency'], cost_source=override.get('cost_source', 'manual') if override['cost'] is not None else 'unknown', cost_note=override.get('cost_note', '人工核对的当前持仓成本。'))
            apply_manual_cost(h, manual_profit)
            from .instruments import apply_quote_approval
            source_instrument = h.get('market','')+':'+h['symbol']
            h = apply_quote_approval(vault, snap, h)
            meta = identify(snap['source'], h, category_override=override.get('category'))
            if representation:
                meta={**meta,'market':'none','icon':'receipt','category':'other','proxy':None,
                    'note':'凭证原始份额保留待核对；不能与对应资产数量相加或用差额推算收益。'}
            h['custom_tags'] = [custom_tags[t] for t in taxonomy['assignments'].get(meta['id'], []) if t in custom_tags]
            h['category'] = meta['category']
            for field in ('exposure', 'liquidity'):
                if override.get(field):
                    meta[field] = override[field]
            market = vault.get('market_data', meta['id'], {})
            risk_data = market.get('risk')
            automatic, risk_reason = default_risk(meta, risk_data)
            risk_mode = override.get('risk_mode', 'manual' if 'risk' in override else 'auto')
            provisional = False
            if risk_mode == 'auto':
                h['risk'] = automatic
                if automatic == 'unclassified' and meta['icon'] not in ('receipt', 'adjustment'):
                    if h0['risk'] != 'unclassified':
                        h['risk'], risk_reason = h0['risk'], '沿用导入记录中的风险分类。'
                    elif source_value and meta.get('risk_floor'):
                        h['risk'], provisional = meta['risk_floor'], True
                        risk_reason = '按已识别产品类型暂列中风险。有至少 60 个有效日收益后按历史波动调整。'
            h.update(instrument_id=meta['id'], market=meta['market'], icon=meta['icon'], issuer=meta['issuer'],
                     exposure=meta['exposure'], exposure_label=EXPOSURES.get(meta['exposure'], '待确认'),
                     liquidity=meta['liquidity'], liquidity_label=LIQUIDITY.get(meta['liquidity'], '待确认'),
                     risk_mode=risk_mode, risk_reason=risk_reason if risk_mode == 'auto' else '手动分类', risk_provisional=provisional,
                     volatility=risk_data, original_value=h['value'], original_price=h['price'],
                     official_quote=market.get('quote'), estimate_quote=market.get('estimate'),
                     market_error=market.get('error', ''), estimate_error=market.get('estimate_error', ''),
                     history_error=market.get('history_error',''),
                     valuation_kind='balance' if h['category'] in ('cash', 'money_fund') else 'statement',
                     price_source='手工余额' if snap['method'] == 'cash' else '最近持仓记录',
                     valuation_note=meta['note'], excluded=False, exclusion_reason=None,
                     hidden_by_default=bool(receipt_match), receipt_match=receipt_match,
                     cash_account_id=snap.get('summary', {}).get('cash_account_id'))
            if h['name'] == h['symbol'] and meta.get('display_name'):
                h['name'] = meta['display_name']
            if snap.get('summary', {}).get('valuation') == 'quantity':
                h.update(valuation_kind='quantity', price_source='已核验 API 数量',
                         valuation_note='持仓数量已核验；来源不提供市值，等待已确认标的的独立行情估值。')
                position_quote=snap.get('summary',{}).get('position_quotes',{}).get('prices',{}).get(source_instrument)
                if (position_quote and h.get('price_as_of')==position_quote['price_as_of'] and
                        h.get('price') is not None and D(h['price'])==D(position_quote['price'])):
                    h.update(valuation_kind='quote',price_source=snap['summary'].get('provider','来源')+'买卖中价',
                        valuation_note='独立核验数量后按代码读取买卖报价，以中价估值；时间为读取时间。',quote_timestamp_kind='retrieved')
            selected = market.get('quote')
            estimate = market.get('estimate')
            if include_estimates and estimate and selected and estimate.get('anchor_date') == selected.get('nav_date'):
                if datetime.fromisoformat(estimate['as_of']) > datetime.fromisoformat(selected['as_of']):
                    selected = estimate
            if selected and not representation and not source_value and h['quantity'] is not None and h['category'] not in ('cash', 'money_fund'):
                qtime = datetime.fromisoformat(selected['as_of'])
                old_time = datetime.fromisoformat(h['price_as_of']) if h.get('price_as_of') else None
                # Convert quote currency into the holding's original currency; cost remains in that currency.
                if selected['currency'] == h['currency']:
                    unit = D(selected['price'])
                elif selected['currency'] in rates and h['currency'] in rates:
                    unit = D(selected['price']) / rates[selected['currency']] * rates[h['currency']]
                else:
                    unit = None
                if unit is not None and (old_time is None or qtime >= old_time):
                    h.update(price=str(unit), value=str(D(h['quantity']) * unit), price_as_of=selected['as_of'],
                             valuation_kind=selected['kind'], price_source=selected['source'],
                             valuation_note=selected.get('note', ''), quote_timestamp_kind=selected.get('timestamp_kind', 'market'))
            if h['category'] == 'money_fund':
                h['valuation_note'] = '沿用已确认余额；收益结转会改变份额，请定期更新资产证明。'
            legacy.apply_valuation(snap, h)
            if connector_source:
                h.update(valuation_kind='source',price_source=snap['summary']['provider']+'来源金额',
                         valuation_note=h.get('note') or '沿用已核对的来源金额；独立行情不会重估此快照。',
                         quote_timestamp_kind=snap['summary'].get('timestamp_kind','source'),
                         reported_returns=snap['summary'].get('reported_returns',{}).get(source_instrument))
                provenance = connector_provenance(snap)
                if h['reported_returns'] and provenance:
                    h['reported_returns_source'] = provenance
            price_time = h.get('price_as_of')
            age_hours = (datetime.now(timezone.utc) - datetime.fromisoformat(price_time)).total_seconds() / 3600 if price_time else None
            stale_hours = 36 if meta['market'] == 'crypto' else 168 if meta['market'] == 'cn_fund' else 96
            h['price_stale'] = bool(age_hours is not None and age_hours > stale_hours)
            if archive.duplicate(snap, meta):
                h.update(excluded=True, exclusion_reason='equity_duplicate', valuation_note='与更新的持仓记录重复，本行未计入合计。')
                excluded_count += 1
            if receipt_match:
                h.update(excluded=True, exclusion_reason='representation_receipt' if representation else 'earn_receipt',
                         valuation_note='对应资产已纳入统计，本条仅保留原始凭证份额供核对；不同单位不相加、不单独估值或计算盈亏。')
                excluded_count += 1
            elif representation:
                h.update(valuation_note=meta['note'],price_source='凭证待核对')
            value = convert(h['value'], h['currency'])
            cost = convert(h['cost'], h['cost_currency'])
            if h['cost_currency'] == 'USDT' and h['cost'] is not None:
                stable_quote = vault.get('market_data', 'crypto:USDT', {}).get('quote')
                stable_rate = snap.get('summary', {}).get('usdt_usd')
                if stable_quote and stable_quote.get('currency') == 'USD' and datetime.fromisoformat(stable_quote['as_of']) >= datetime.fromisoformat(snap['as_of']):
                    stable_rate = stable_quote['price']
                if selected and selected.get('usdt_usd') and h['price_as_of'] == selected['as_of']:
                    stable_rate = selected['usdt_usd']
                cost = convert(D(h['cost']) * D(stable_rate), 'USD') if stable_rate is not None else None
            if h['excluded']:
                value, cost = None, None
            elif value is None:
                missing += 1
            else:
                gross += value
                if h['category'] != 'cash':
                    noncash_value += value
                if h['valuation_kind'] == 'estimate':
                    estimated_value += value
                    estimated_count += 1
            gain = value - cost if value is not None and cost is not None and h['category'] != 'cash' else None
            h['base_cost'] = str(cost) if cost is not None else None
            h['unit_cost'] = str(D(h['cost']) / D(h['quantity'])) if h['cost'] is not None and h['quantity'] is not None and D(h['quantity']) > 0 else None
            h['unrealized_percent'] = str(gain / cost * 100) if gain is not None and cost > 0 else None
            if gain is not None:
                pnl += gain
                known_value += value
                known_cost_count += 1
            profit = resolve_profit(h, manual_profit, convert, base, gain, cost)
            effective = profit['unrealized']
            if effective is not None:
                effective_pnl += D(effective)
                effective_value += value if value is not None else D(0)
                effective_count += 1
                reference_count += int(profit['pnl_rate_estimated'])
                if profit['pnl_basis'] is not None:
                    effective_basis += D(profit['pnl_basis'])
                    effective_basis_count += 1
            filters = {c: (str(convert(h['value'], h['currency']) / rates[base] * rates[c]) if base in rates and c in rates and value is not None else str(value) if c == base and value is not None else None) for c in ('USD', 'CNY', 'HKD', 'SGD')}
            h['threshold_values'] = filters
            holdings.append({**h, **profit, 'id': identity, 'snapshot_id': snap['id'], 'source': snap['source'],
                'account': account_name(vault, snap), 'account_id': snap.get('account_id'),
                'partition_id': snap.get('partition_id', 'holdings'),
                'partition_label': partition_label(snap, manifests.get(snap.get('platform_id'), {})),
                'as_of': snap['as_of'], 'method': snap['method'], 'base_value': str(value) if value is not None else None})
        for currency, amount in snap.get('liabilities', {}).items():
            debt = convert(amount, currency)
            if debt is None:
                missing += 1
            else:
                debts += debt
    for h in holdings:
        h['weight'] = str(D(h['base_value']) / gross * 100) if h['base_value'] is not None and gross else None
    from .portfolio_partitions import annotate
    partitions = annotate(holdings, snapshots, base, manifests)
    effective_summary = {'unrealized': str(effective_pnl) if effective_count else None,
        'percent': str(effective_pnl / effective_basis * 100) if effective_basis > 0 and effective_basis_count == effective_count else None,
        'rate_estimated': bool(reference_count),
        'coverage': str(effective_value / noncash_value * 100) if noncash_value else '0',
        'known_value': str(effective_value), 'invested_value': str(noncash_value)}
    return {'tag_catalog': public_catalog(taxonomy), 'base': base, 'gross': str(gross), 'liabilities': str(debts), 'net': str(gross - debts), 'missing_valuations': missing, 'holdings': holdings, 'sources': [{**partitions.get(s['id'], {}), **{k: s[k] for k in ('id', 'source', 'as_of', 'fetched_at', 'method', 'warnings', 'summary')}, 'account': account_name(vault, s)} for s in snapshots], 'fx_as_of': fx['as_of'], 'reported_returns': summarize_reported_returns(holdings), 'pnl': effective_summary, 'cost_pnl': {'unrealized': str(pnl) if known_cost_count else None, 'coverage': str(known_value / noncash_value * 100) if noncash_value else '0', 'known_value': str(known_value), 'invested_value': str(noncash_value)}, 'valuation': {'include_estimates': include_estimates, 'estimated_value': str(estimated_value), 'estimated_count': estimated_count, 'estimated_weight': str(estimated_value / gross * 100) if gross else '0', 'excluded_count': excluded_count}, 'generated_at': now()}


def record_observation(vault, base='USD'):
    state = dashboard(vault, base)
    if not state['holdings'] or state['missing_valuations']:
        return
    # One observation per calendar day and base; no invented historical FX conversion.
    stamp = datetime.now().astimezone().date().isoformat()
    composition = sorted((s['source'], s['account']) for s in state['sources'])
    vault.put('observation', f'{stamp}:{base}', {'date': stamp, 'base': base, 'net': state['net'], 'gross': state['gross'], 'accounts': composition,
        'snapshot_ids': sorted(s['id'] for s in state['sources']), 'at': now()})
