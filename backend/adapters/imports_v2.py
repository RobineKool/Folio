"""Convert independently verified acquisition evidence into account-bound snapshots."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from .package import AdapterError, canonical, digest
from .protocol import ImportSet
from ..models import Snapshot, Holding


@dataclass(frozen=True)
class Acquisition:
    responses: dict
    subject: str
    service: str
    acquired_at: str
    policy: dict
    scopes: dict

    def payload(self):
        # Identity/credential responses never cross the parser boundary.
        return {'responses': self.responses, 'acquired_at': self.acquired_at, 'selected_scopes':list(self.scopes)}


def bind(service, connection, package, acquired: Acquisition, result: ImportSet):
    from .metadata import account_revision
    manifest = package['manifest']
    mapping = connection['partition_map']
    from .gateway import selected_scopes
    scopes = set(selected_scopes(manifest, mapping))
    service.check_scope_bindings(connection['account_id'],mapping)
    if set(b.scope for b in result.batches) != scopes or set(acquired.scopes) != scopes or set(mapping) != scopes:
        raise AdapterError('V2_SCOPE_MISMATCH：查询范围与授权范围不同。')
    account = service.vault.get('account', connection['account_id'])
    fingerprint = digest(canonical([acquired.service, acquired.subject]))
    if account.get('fingerprint') not in (None, fingerprint):
        raise AdapterError('V2_ACCOUNT_MISMATCH：查询属于另一个账户。')
    if any(a['id'] != account['id'] and a.get('fingerprint') == fingerprint for a in service.accounts()):
        raise AdapterError('同一真实账户已绑定，请使用已有账户。')
    policy = {'id': acquired.policy['id'], 'version': str(acquired.policy['version']), 'digest': digest(canonical(acquired.policy))}
    result_rows = []
    for batch in result.batches:
        proof = acquired.scopes[batch.scope]
        if set(batch.evidence) != set(proof['operations']) or not proof.get('complete'):
            raise AdapterError('V2_INCOMPLETE：缺少完整的主程序获取证据。')
        if batch.as_of != datetime.fromisoformat(acquired.acquired_at):
            raise AdapterError('V2_DATE：API 快照必须使用本次核验的获取时间。')
        inventory = {(h.market,h.symbol): h.quantity for h in batch.holdings}
        if inventory != proof['inventory'] or (not inventory and not proof['empty_confirmed']):
            raise AdapterError('V2_INVENTORY：解析数量与完整查询结果不一致。')
        if batch.kind != proof['kind'] or any(h.cost is not None for h in batch.holdings):
            raise AdapterError('V2_SEMANTICS：估值类型或成本证据不支持。')
        if batch.kind == 'valued':
            if batch.totals != proof['totals'] or any(h.value != proof['values'][(h.market,h.symbol)] for h in batch.holdings):
                raise AdapterError('V2_TOTALS：解析市值与来源证据不一致。')
        # Currency and asset namespace come from the reviewed inventory contract.
        if any(h.currency != proof['currency'] or h.category != proof.get('category',h.category) for h in batch.holdings):
            raise AdapterError('V2_CURRENCY：计价币种与核验范围不一致。')
        holdings = [Holding(**{**h.model_dump(), 'quote_approved':False, 'risk':'unclassified', 'price':None, 'price_as_of':None, 'settled':None}) for h in batch.holdings]
        partition = mapping[batch.scope]
        service.scope(manifest['id'], account['id'], partition)
        source_hash = digest(canonical({'policy': policy, 'scope': batch.scope, 'at': acquired.acquired_at,
                                        'response_digest': proof['response_digest']}))
        evidence = {'scope':batch.scope, 'operations':proof['operations'], 'complete':True,
                    'empty_confirmed':proof['empty_confirmed'], 'response_digest':proof['response_digest'],
                    'rows':len(inventory), 'kind':batch.kind, 'policy':policy}
        snapshot = Snapshot(source='custom.'+manifest['id'], platform_id=account['platform_id'],
            account_id=account['id'], partition_id=partition, connection_id=connection['id'],
            account=account.get('legacy_account', account['id']), as_of=batch.as_of, holdings=holdings,
            method='adapter', source_hash=source_hash, warnings=list(dict.fromkeys([*proof.get('warnings',[]),*batch.warnings])),
            adapter={'id':manifest['id'],'version':manifest['version'],'digest':package['digest'],'protocol':2,'policy':policy},
            summary={'account_fingerprint':fingerprint,'acquisition':evidence,'valuation':batch.kind,
                     'quote_markets':proof.get('quote_markets',[]),
                     'totals':{k:str(v) for k,v in batch.totals.items()}})
        result_rows.append({'snapshot':snapshot, 'fingerprint':fingerprint, 'document_hash':source_hash,
            'content_hash':digest(canonical(snapshot.model_dump(mode='json', exclude={'fetched_at'}))),
            'account_revision':account_revision(account), 'connection_revision':connection['revision']})
    return {'batches':result_rows, 'connection_id':connection['id']}


def preview(service, parsed):
    from ..portfolio import latest_snapshots
    from ..identities import current_key
    latest_snapshots(service.vault)
    entries = []
    for item in parsed['batches']:
        snap = item['snapshot']
        old = service.vault.get('current', current_key(snap.model_dump()))
        item['expected_current'] = old['id'] if old else None
        before = {(h.get('market',''),h['symbol']):h for h in old['holdings']} if old else {}
        after = {(h.market,h.symbol):h.model_dump(mode='json') for h in snap.holdings}
        def financial_state(holding):
            # Quote consent and host bookkeeping are not changes to source holdings.
            amounts = tuple(Decimal(str(holding[f])) if holding.get(f) is not None else None
                            for f in ('quantity', 'value', 'cost'))
            return amounts + (holding.get('currency'), holding.get('category'))
        entries.append({'snapshot':snap.model_dump(mode='json'), 'diff':{
            'added':len(after.keys()-before.keys()), 'removed':len(before.keys()-after.keys()),
            'changed':sum(financial_state(before[k]) != financial_state(after[k]) for k in before.keys() & after.keys()),
            'historical':bool(old and snap.as_of < datetime.fromisoformat(old['as_of']))}})
    return service.registry.preview('import', parsed, {**entries[0], 'batches':entries,
        'account_name':service.vault.get('account', parsed['batches'][0]['snapshot'].account_id)['name'],
        'account_fingerprint':parsed['batches'][0]['fingerprint'][:12]})


def save(service, parsed, *, automatic=False, approve_quotes=False):
    from .metadata import account_revision
    from .registry import permission_hash
    import secrets
    from ..identities import current_key
    with service.vault.transaction():
        connection = service.vault.get('adapter_connection', parsed['connection_id'])
        if connection:service.check_scope_bindings(connection['account_id'],connection['partition_map'])
        for item in parsed['batches']:
            snap = item['snapshot']
            package, account = service.scope(snap.adapter['id'], snap.account_id, snap.partition_id)
            service.registry.policy(snap.adapter['policy']['id'], snap.adapter['policy']['digest'])
            if (account_revision(account) != item['account_revision'] or package['digest'] != snap.adapter['digest']
                    or not connection or connection['revision'] != item['connection_revision']):
                raise AdapterError('版本、连接或账户已变化，请重新预览。')
            current = service.vault.get('current',current_key(snap.model_dump()))
            if 'expected_current' in item and item['expected_current'] != (current['id'] if current else None):
                raise AdapterError('持仓已变化，请重新预览。')
        results=[]
        for item in parsed['batches']:
            # The transaction already compared every scope against the original revision.
            item={**item,'account_revision':account_revision(service.vault.get('account',item['snapshot'].account_id))}
            results.append(service.save_parsed(item,automatic=True,approve_quotes=approve_quotes))
        if not automatic:
            connection.update(verified=True,permissions=permission_hash(package['manifest']),revision=secrets.token_hex(16))
            service.vault.put('adapter_connection',connection['id'],connection)
        return {'id':results[0]['id'],'results':results,'duplicate':all(r.get('duplicate',False) for r in results)}
