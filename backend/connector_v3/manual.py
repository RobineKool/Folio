"""Bind explicitly selected manual inventories to signed source coverage.

This grants no source authority: the snapshot remains a manual entry. Unknown
historical records are never reclassified. Only this newly confirmed full
inventory receives coverage derived from the installed package and target.
"""
from types import SimpleNamespace

from .coverage import describe, slots
from .errors import ConnectorError


def bind(service, snapshot):
    record = service.vault.get('connector_package', snapshot.platform_id)
    if not record:
        return {}
    package = service.load(snapshot.platform_id, inactive=True)
    manifest, _ = package.contents()
    candidates = []
    for connection in service.vault.all('connector_connection'):
        if connection['account_id'] != snapshot.account_id or connection['adapter_id'] != manifest.id:
            continue
        mapping = connection.get('partition_map') or {scope: scope for scope in connection['scopes']}
        candidates.extend(scope for scope, partition in mapping.items() if partition == snapshot.partition_id)
    if not candidates and snapshot.partition_id in manifest.scopes:
        candidates = [snapshot.partition_id]
    if not candidates or any(scope not in manifest.scopes for scope in candidates):
        raise ConnectorError('PARTITION')
    descriptions = []
    normalized = []
    for scope in sorted(set(candidates)):
        holdings = [holding.model_copy(deep=True) for holding in snapshot.holdings]
        # Reuse the host's conservative instrument classification. A broad
        # publisher selector alone cannot turn arbitrary user input into a
        # stock/fund. Unrecognized markets require an explicit CSV market.
        for holding in holdings:
            if holding.market:
                continue
            from ..instruments import identify
            market=identify('manual',holding.model_dump(mode='json'))['market']
            if market!='none':holding.market=market
        data = describe(manifest, SimpleNamespace(scope=scope, holdings=holdings, liabilities=snapshot.liabilities))
        if not data:
            data = {'coverage_units': {scope: {'holdings': list(range(len(holdings))),
                                               'liabilities': list(snapshot.liabilities)}},
                    'identity_partition': manifest.scopes[scope].identity_partition or scope}
        descriptions.append((slots(manifest, [scope]), data))
        normalized.append(holdings)
    if any(value != descriptions[0] or holdings != normalized[0]
           for value, holdings in zip(descriptions[1:], normalized[1:])):
        raise ConnectorError('PARTITION')
    snapshot.holdings = normalized[0]
    selected=sorted(set(candidates))[0]
    return {**descriptions[0][1], 'manual_coverage': {
        'protocol': 3, 'package_digest': package.digest, 'scope': selected,
        'label': manifest.scopes[selected].label}}
