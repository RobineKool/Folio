"""Disjoint recursive acquisition when a source explicitly reports more data."""
from collections import Counter
from pydantic import Field,model_validator

from ..adapters.package import canonical
from .schema import Strict,Name
from .errors import ConnectorError

CAPABILITY='http.activity_split.v1'


class SplitWindows(Strict):
    more_field: Name
    size_parameter: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,59}$')
    start_field: Name | None = None
    end_field: Name | None = None
    limit_field: Name | None = None
    max_depth: int = Field(default=20,strict=True,ge=0,le=20)
    max_requests: int = Field(default=100,strict=True,ge=1,le=100)

    @model_validator(mode='after')
    def distinct(self):
        fields=[self.more_field,*[value for value in (self.start_field,self.end_field,self.limit_field) if value]]
        if len(set(fields))!=len(fields) or bool(self.start_field)!=bool(self.end_field):raise ValueError('Distinct split metadata fields required')
        return self


def validate(proof,manifest,method):
    from .http import HttpSpec
    from .position_reconstruction import MAX_MILLISECONDS
    active={name:rule for name,rule in proof.operations.items() if rule.split_windows}
    if not active:return
    if CAPABILITY not in manifest.required_host_capabilities or proof.activity is None:raise ValueError('Missing activity split capability')
    sources={source.operation:source for source in proof.activity.sources}
    for name,rule in active.items():
        split=rule.split_windows;window=rule.activity_windows;operation=manifest.operations[name]
        spec=HttpSpec.model_validate(operation.spec)
        if name not in sources or window is None or rule.max_pages!=1 or rule.scan_pages or rule.for_each or rule.cursor_field or rule.numbered_pages:
            raise ValueError('Splits require an independent bounded activity window source')
        expected={window.start_argument,window.end_argument}
        if (set(operation.parameters)!=expected or set(spec.parameters.values())!=expected or len(spec.parameters)!=2 or
                type(spec.constants.get(split.size_parameter)) is not int or not 1<=spec.constants[split.size_parameter]<=1000):
            raise ValueError('Unverifiable split request')
        for key in expected:
            field=operation.parameters[key]
            if (field.type!='integer' or not field.required or field.minimum!=0 or field.maximum!=MAX_MILLISECONDS or
                    field.default is not None):raise ValueError('Invalid split interval argument')
        keys=[split.more_field,*[key for key in (split.start_field,split.end_field,split.limit_field) if key]]
        if (any(key not in spec.fields or spec.fields[key].optional or spec.fields[key].kind!='scalar' for key in keys) or
                len({spec.fields[key].path for key in keys})!=len(keys)):
            raise ValueError('Missing or aliased split metadata')
        if any(condition.when_operation in active for candidate in proof.operations.values()
                for condition in [*candidate.checks,*candidate.row_checks]):raise ValueError('Split metadata cannot control another assertion')


def collect(name,rule,proof,manifest,observed,*,take,subject,receipts,acquired_at,budget,history_start=None,history_end=None):
    from .http_activity import intervals,source_time,events
    from .http_evidence import check
    from .position_reconstruction import timestamp,milliseconds
    source=next(source for source in proof.activity.sources if source.operation==name)
    split=rule.split_windows;window=rule.activity_windows;end=history_end if history_end is not None else milliseconds(acquired_at)
    size=manifest.operations[name].spec['constants'][split.size_parameter]
    rows=[];refs=[];metadata=[];states=[];scanned=0;seen=set();parents=[]
    for initial in intervals(proof.activity,window,end,start=history_start):
        queue=[(*initial,0)]
        while queue:
            budget();start,stop,depth=queue.pop()
            if len(refs)>=split.max_requests:raise ConnectorError('LIMIT')
            arguments={window.start_argument:start,window.end_argument:stop}
            ref,data=take(name,arguments);refs.append(ref)
            if rule.subject and str(data[rule.subject])!=subject:raise ConnectorError('IDENTITY')
            meta={key:value for key,value in data.items() if key!=rule.rows};check(meta,rule.checks,observed)
            more=data[split.more_field];batch=data[rule.rows]
            if type(more) is not bool or not isinstance(batch,list) or len(batch)>size:raise ConnectorError('INCOMPLETE')
            if (split.start_field and timestamp(data[split.start_field])!=start or
                    split.end_field and timestamp(data[split.end_field])!=stop or
                    split.limit_field and (type(data[split.limit_field]) is not int or data[split.limit_field]!=size)):
                raise ConnectorError('EVIDENCE')
            scanned+=len(batch)
            if scanned>100000:raise ConnectorError('LIMIT')
            local=set()
            for row in batch:
                budget();check(row,rule.row_checks,observed)
                at=source_time(source,row[source.time]);keys=[row[key] for key in rule.unique]
                if (not start<=at<=stop or at>milliseconds(receipts[ref]['at']) or
                        any(type(key) not in (str,int) or key=='' for key in keys)):raise ConnectorError('EVIDENCE')
                key=canonical(keys) if keys else canonical(row)
                if key in local and not source.occurrences:raise ConnectorError('INCOMPLETE')
                local.add(key)
            # Parent truncation is not imported, but cannot hide malformed rows.
            events(source,batch,{'start':start,'end':stop},quote_asset=proof.activity.quote_asset,budget=budget)
            states.append({'arguments':arguments,'metadata':meta,'rows':sorted(canonical(row).hex() for row in batch)})
            metadata.append(meta)
            if more:
                if start==stop or depth>=split.max_depth:raise ConnectorError('INCOMPLETE')
                parents.append((start,stop,Counter(canonical(row) for row in batch)))
                mid=(start+stop)//2
                queue.extend([(mid+1,stop,depth+1),(start,mid,depth+1)])
            else:
                if len(rows)+len(batch)>10000:raise ConnectorError('LIMIT')
                if seen&local and not source.occurrences:raise ConnectorError('INCOMPLETE')
                seen.update(local);rows.extend(batch)
    for start,stop,parent in parents:
        children=Counter()
        for row in rows:
            budget()
            if start<=source_time(source,row[source.time])<=stop:children[canonical(row)]+=1
        if any(children[row]<count for row,count in parent.items()):raise ConnectorError('INCOMPLETE')
    return {'metadata':metadata,'rows':rows,'refs':refs,'split_states':states,'scanned_rows':scanned}
