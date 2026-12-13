"""Bind activity cutoffs to both complete wallet observations, never guest clocks."""
from collections import Counter

from ..adapters.package import canonical
from .errors import ConnectorError
from .http_activity import source_time,events


def protected_metadata(rule,data):
    controlled=set()
    if rule.numbered_pages:controlled.update((rule.numbered_pages.total_field,rule.numbered_pages.page_field))
    if rule.split_windows:
        split=rule.split_windows;controlled.update((split.more_field,split.start_field,split.end_field,split.limit_field))
    metadata=data['metadata']
    values=metadata if rule.activity_windows or rule.scan_pages or rule.split_windows else [metadata]
    return {canonical({key:value for key,value in item.items() if key not in controlled}) for item in values}


def compare(activity,proof,runs,anchors,*,budget):
    """Only zero-cash rewards with checked cumulative balances may grow late.

    Ordinary trades after the first observed-wallet cutoff are rejected even
    when a buy and sell cancel in quantity. The next quiet run may prove them.
    """
    first,last=anchors
    if first>last:raise ConnectorError('EVIDENCE')
    counter_assets=[]
    for observed in runs:
        assets=set()
        for counter in activity.costs.counters:
            assets.update(row[counter.asset] for row in observed[counter.operation]['rows'])
        counter_assets.append(assets)
    for source in activity.sources:
        budget();name=source.operation;rule=proof.operations[name]
        old,new=runs[0][name],runs[1][name]
        if (canonical(old.get('queries',{}))!=canonical(new.get('queries',{})) or
                protected_metadata(rule,old)!=protected_metadata(rule,new)):raise ConnectorError('INCOMPLETE')
        common=[];late=[]
        for index,observed in enumerate((old,new)):
            rows=[]
            for row in observed['rows']:
                budget();at=source_time(source,row[source.time])
                if at>anchors[index]:raise ConnectorError('INCOMPLETE')
                if at<=first:rows.append(canonical(row))
                elif index==1:late.append(row)
            common.append(Counter(rows))
        if common[0]!=common[1]:raise ConnectorError('INCOMPLETE')
        normalized=events(source,late,{'start':first,'end':last},quote_asset=activity.quote_asset,budget=budget)
        for event in normalized:
            budget()
            if (event.kind!='reward' or event.reward_group!=activity.costs.reward_group or event.fees is None or
                    any(fee.quantity!='0' for fee in event.fees) or
                    event.asset not in counter_assets[0]&counter_assets[1]):raise ConnectorError('INCOMPLETE')
    return {'first_wallet_cutoff':first,'closing_wallet_cutoff':last}
