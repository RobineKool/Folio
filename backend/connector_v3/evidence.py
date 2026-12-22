"""Independent, declarative checks against host-acquired observations.

Selectors and source semantics are publisher declarations included in consent.
This layer verifies that the guest did not invent, omit or alter that evidence;
it does not certify a publisher's economic interpretation of a source.
"""
from typing import Literal

from pydantic import Field

from ..adapters.package import read_json
from .errors import ConnectorError
from .schema import Strict, Name, Batch, Identity


class JsonStatementProof(Strict):
    kind: Literal['json_statement']
    scope: Name
    identity_kind: Literal['stable','weak'] = 'stable'
    identity: str = 'account'
    as_of: str = 'as_of'
    shape: str = 'kind'
    holdings: str = 'holdings'
    totals: str = 'totals'
    liabilities: str | None = None
    complete: str = 'complete'
    valuation: str | None = None
    warnings: str | None = None


def select(value,path):
    if not isinstance(path,str) or not path or len(path)>200:
        raise ConnectorError('EVIDENCE')
    current=value
    for key in path.split('.'):
        if not isinstance(current,dict) or key not in current:
            raise ConnectorError('EVIDENCE')
        current=current[key]
    return current


def statement_proof(manifest, proof):
    if proof.get('kind') != 'text_portfolio' or proof.get('adjustment_symbol'):
        return proof
    # A single signed coverage selector may name the standalone difference.
    scope = manifest.scopes[proof['scope']]
    prefixes = {rule.symbol_prefix for unit in scope.covers for rule in manifest.coverage[unit].holdings
                if rule.symbol_prefix and rule.category in (None, 'other') and not rule.market
                and rule.currency in (None, proof['currency'])}
    if len(prefixes) == 1:
        return {**proof, 'adjustment_symbol': prefixes.pop() + proof['currency']}
    return proof


def statement(proof,observation,receipt,*,deadline=None,cancel=None):
    try:
        if proof.get('kind') in ('text_portfolio','paged_portfolio'):
            # Never run publisher-supplied regular expressions in the server.
            import time,threading
            from .isolate import execute
            result=execute('text_evidence' if proof['kind']=='text_portfolio' else 'paged_evidence',
                {'proof':proof,'observation':observation,'receipt':receipt},
                deadline=min(deadline,time.monotonic()+5) if deadline is not None else time.monotonic()+5,
                cancel=cancel or threading.Event())
            return Identity.model_validate(result['identity']),Batch.model_validate(result['batch'])
        spec=JsonStatementProof.model_validate(proof)
        source=read_json(observation['text'])
        if select(source,spec.complete) is not True:
            raise ConnectorError('INCOMPLETE')
        rows=select(source,spec.holdings)
        identity=Identity(kind=spec.identity_kind,value=select(source,spec.identity),evidence=[receipt])
        batch=Batch(scope=spec.scope,kind=select(source,spec.shape),as_of=select(source,spec.as_of),timestamp_kind='source',
            holdings=rows,totals=select(source,spec.totals),liabilities=select(source,spec.liabilities) if spec.liabilities else {},
            valuation=select(source,spec.valuation) if spec.valuation else 'market',
            warnings=select(source,spec.warnings) if spec.warnings else [],
            evidence=[receipt],empty_evidence=receipt if rows==[] else None)
        return identity,batch
    except ConnectorError:
        raise
    except Exception:
        raise ConnectorError('EVIDENCE') from None


def validate_method_proofs(manifest):
    """Installation check, before any native driver or file operation starts."""
    from .desktop import DesktopSpec
    from .desktop_evidence import BalanceProof
    from .desktop_positions import CLOSED_POSITIONS_CAPABILITY, PositionProof
    for method in manifest.methods.values():
        if method.proof is None:
            if method.kind in ('desktop','browser'):raise ConnectorError('EVIDENCE')
            continue
        try:
            kind=method.proof.get('kind')
            if kind=='http_portfolio':
                from .http_evidence import validate
                if method.kind!='api':raise ValueError('HTTP proof requires API method')
                validate(method.proof,manifest,method)
                continue
            if kind=='browser_portfolio':
                from .browser_evidence import validate
                validate(method.proof,manifest,method)
                continue
            if method.kind!='desktop':raise ValueError('Unsupported method proof')
            if kind=='desktop_balances':
                proof=BalanceProof.model_validate(method.proof)
                reads=[proof.identity_operation,proof.observation_operation];actions=[]
            elif kind=='desktop_positions':
                proof=PositionProof.model_validate(method.proof)
                if proof.omit_closed_positions and CLOSED_POSITIONS_CAPABILITY not in manifest.required_host_capabilities:
                    raise ValueError('Missing closed-position capability')
                reads=[proof.identity_operation,proof.count_operation,*(g.operation for g in proof.groups)]
                actions=[proof.refresh_operation]
            else:raise ValueError('Unsupported proof')
            if method.scopes!=[proof.scope] or manifest.scopes[proof.scope].kind!='quantity_value':raise ValueError('Invalid coverage')
            if set(reads+actions)-set(method.operations):raise ValueError('Undeclared operation')
            if any(manifest.operations[o].capability!='desktop.read' for o in reads):raise ValueError('Invalid read')
            if any(manifest.operations[o].capability!='desktop.invoke' for o in actions):raise ValueError('Invalid action')
            targets=[DesktopSpec.model_validate(manifest.operations[o].spec).target for o in method.operations]
            if any(t!=targets[0] for t in targets):raise ValueError('Mixed windows')
        except Exception:raise ConnectorError('EVIDENCE') from None


def same_batch(left,right):
    """Compare exact decimal amounts, not incidental trailing-zero formatting."""
    from decimal import Decimal
    def normalized(batch):
        value=batch.model_dump()
        for row in value['holdings']:
            for key in ('quantity','price','value','cost','settled'):
                if row[key] is not None:row[key]=Decimal(row[key])
            if row['reported_returns']:
                for key in ('daily','cumulative','percent','unit_cost'):
                    if row['reported_returns'][key] is not None:
                        row['reported_returns'][key]=Decimal(row['reported_returns'][key])
        for key in ('totals','liabilities'):
            value[key]={c:Decimal(v) for c,v in value[key].items()}
        if value.get('reported_totals'):
            for key in ('daily','cumulative'):
                if value['reported_totals'][key] is not None:value['reported_totals'][key]=Decimal(value['reported_totals'][key])
        if value['cost_activity']:
            for trade in value['cost_activity']['trades']:
                for key in ('quantity','amount','fee'):trade[key]=Decimal(trade[key])
        return value
    return normalized(left)==normalized(right)


def verify(manifest,output,*,cancel=None):
    if output.simulation:
        raise ConnectorError('EVIDENCE')
    from .schema import Result
    if output.method in manifest.methods and manifest.methods[output.method].proof is not None:
        validate_method_proofs(manifest)
        if not output.acquired_at:raise ConnectorError('EVIDENCE')
        proof=manifest.methods[output.method].proof
        if proof['kind']=='http_portfolio':
            from .http_evidence import verify as verify_http
            return verify_http(proof,manifest,output,cancel=cancel)
        if proof['kind']=='browser_portfolio':
            from .browser_evidence import verify as verify_browser
            return verify_browser(proof,manifest,output,cancel=cancel)
        from .desktop_evidence import verify_balances
        from .desktop_positions import verify_positions
        checker=verify_balances if proof['kind']=='desktop_balances' else verify_positions
        return checker(proof,manifest,output,acquired_at=output.acquired_at)
    import time,threading
    cancel=cancel or threading.Event()
    deadline=min(output.deadline or float('inf'),time.monotonic()+30)
    result=Result.model_validate(output.result)
    read_refs=set()
    for batch in [*result.history,*result.batches]:
        if cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        if len(batch.evidence)!=1:
            raise ConnectorError('EVIDENCE')
        ref=batch.evidence[0]
        receipt=output.receipts.get(ref)
        if not receipt or not receipt['complete']:
            raise ConnectorError('EVIDENCE')
        operation=manifest.operations[receipt['operation']]
        if operation.capability!='file.read_text' or not operation.spec.get('proof'):
            raise ConnectorError('EVIDENCE')
        identity,expected=statement(statement_proof(manifest,operation.spec['proof']),receipt['data'],ref,deadline=deadline,cancel=cancel)
        if not same_batch(batch,expected) or result.identity.value!=identity.value or result.identity.kind!=identity.kind or ref not in result.identity.evidence:
            raise ConnectorError('EVIDENCE')
        # The host text verifier builds exactly one optional non-security,
        # non-cash line from the reconciled statement difference. Guests cannot
        # supply row roles or turn an arbitrary symbol into an adjustment.
        if operation.spec['proof'].get('kind')=='text_portfolio':
            batch._adjustments = {h.symbol for h in expected.holdings if h.category=='other' and not h.market}
        read_refs.add(ref)
    if set(result.identity.evidence)!=read_refs:
        raise ConnectorError('EVIDENCE')
    if output.method in manifest.methods and manifest.methods[output.method].kind=='mail':
        # Every distinct queried attachment must have been verified. A package
        # cannot discard an older statement to conceal a cost-history gap.
        queries=[r for r in output.receipts.values() if manifest.operations[r['operation']].capability=='mail.attachments']
        if len(queries)!=1 or not queries[0]['complete']:raise ConnectorError('EVIDENCE')
        requested={i['source_hash'] for i in queries[0]['data']['items']}
        observed=[output.receipts[ref]['data'].get('source_hash') for ref in read_refs]
        if requested!=set(observed) or len(observed)!=len(set(observed)):raise ConnectorError('EVIDENCE')
    return result
