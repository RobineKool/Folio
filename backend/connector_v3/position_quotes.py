"""Optional quote enrichment for independently reconstructed positions.

Only the host chooses verified symbols. Guests never execute quote operations
or submit prices. Failures preserve proved quantities and unknown valuations.
"""
import time
from datetime import datetime,timezone
from decimal import Decimal,localcontext

from pydantic import Field,model_validator

from ..network import api_settings
from ..adapters.package import canonical,digest
from .schema import Strict,Name,CandidateHolding,money_string
from .errors import ConnectorError
from .http import HttpSpec,HttpBroker

CAPABILITY='http.position_quotes.v1'
QUANTITY_CAPABILITY='http.quantity_quotes.v1'


class PositionQuote(Strict):
    operation: Name
    argument: Name
    symbol: Name
    bid: Name
    ask: Name
    timeout_seconds: int = Field(default=5,strict=True,ge=1,le=10)

    @model_validator(mode='after')
    def distinct(self):
        if len({self.symbol,self.bid,self.ask})!=3:raise ValueError('Distinct quote fields required')
        return self


class QuantityQuote(PositionQuote):
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')


def operations(proof,scopes=None):
    if proof.get('kind')!='http_portfolio':return set()
    return {quote['operation'] for name,rule in proof.get('scopes',{}).items()
        if scopes is None or name in scopes for quote in [rule.get('quote') or (rule.get('positions') or {}).get('quote')] if quote}


def validate(quote,manifest,method,history,scope):
    if not quote:return
    if CAPABILITY not in manifest.required_host_capabilities or quote.operation not in method.operations:
        raise ValueError('Missing position quote capability or consent')
    operation=manifest.operations[quote.operation];spec=HttpSpec.model_validate(operation.spec)
    if (operation.capability!='http.request' or spec.method!='GET' or spec.rows or
            spec.auth.kind not in ('none','header','bearer') or spec.auth.clock_recovery or spec.auth.external_clock or
            set(operation.parameters)!={quote.argument} or list(spec.parameters.values())!=[quote.argument]):
        raise ValueError('Quote must be a single unsigned read by symbol')
    parameter=operation.parameters[quote.argument]
    fields=[quote.symbol,quote.bid,quote.ask]
    if (parameter.type!='string' or not parameter.required or parameter.default is not None or parameter.max_length!=80 or
            any(f not in spec.fields or spec.fields[f].optional or spec.fields[f].kind!='scalar' for f in fields) or
            len({spec.fields[f].path for f in fields})!=3 or set(spec.fields)!=set(fields) or spec.max_bytes>65536):
        raise ValueError('Quote needs distinct symbol/bid/ask and a bounded response')
    if spec.origin!=HttpSpec.model_validate(history.spec).origin:
        raise ValueError('Position quotes must stay at the authorized history origin')


def _allowed(vault):
    # Independent of the public price feeds. Never grants a new operation.
    return vault.get('settings','market',{}).get('include_source_quotes',True) is True


def enrich(vault,package,manifest,connection,result,output,previous,*,cancel):
    proof=manifest.methods[connection['method']].proof or {}
    if not operations(proof,connection['scopes']) or not _allowed(vault):return
    from .http_evidence import HttpPortfolioProof
    from .credentials import load
    value=HttpPortfolioProof.model_validate(proof)
    prior=getattr(previous,'http',None)
    if prior is None:raise ConnectorError('AUTHORIZATION')
    broker=HttpBroker(load(vault,package,manifest,connection),api_settings(vault))
    broker.calls=prior.calls;broker.last_call=prior.last_call
    observed=sum(len(canonical(r['data'])) for r in output.receipts.values())
    try:
        for batch in result.batches:
            rule=value.scopes[batch.scope];quote=rule.positions.quote if rule.positions else rule.quote
            if not quote:continue
            operation=manifest.operations[quote.operation];prices={};audit={}
            for holding in sorted(batch.holdings,key=lambda h:(h.market,h.symbol)):
                if isinstance(quote,QuantityQuote) and holding.market!=quote.market:continue
                if cancel.is_set():raise ConnectorError('CANCELLED')
                key=holding.market+':'+holding.symbol
                if (broker.calls>=200 or output.deadline is None or time.monotonic()>=output.deadline or
                        observed+operation.spec['max_bytes']+1024>16*1024*1024):
                    audit[key]={'available':False,'reason':'budget'};continue
                started=time.monotonic();deadline=min(output.deadline,started+quote.timeout_seconds)
                try:
                    if not _allowed(vault):return
                    observation=broker.execute(operation,{quote.argument:holding.symbol},deadline=deadline,cancel=cancel)
                    observed+=len(canonical(observation.data))
                    if observed>16*1024*1024:raise ConnectorError('LIMIT')
                    source=observation.data['response']
                    if source[quote.symbol]!=holding.symbol:raise ConnectorError('EVIDENCE')
                    money_string(source[quote.bid]);money_string(source[quote.ask])
                    bid,ask=Decimal(source[quote.bid]),Decimal(source[quote.ask])
                    if bid<=0 or ask<bid:raise ConnectorError('EVIDENCE')
                    at=datetime.now(timezone.utc).isoformat()
                    with localcontext() as context:
                        context.prec=160
                        price=(bid+ask)/2;amount=Decimal(holding.quantity)*price
                        values={'price':format(price,'f'),'value':format(amount,'f'),'price_as_of':at}
                        CandidateHolding.model_validate({**holding.model_dump(mode='json'),**values})
                    prices[key]=values
                    audit[key]={'available':True,'at':at,'response_hash':observation.data['response_hash']}
                except ConnectorError as exc:
                    if cancel.is_set() or exc.code=='CANCELLED':raise ConnectorError('CANCELLED') from None
                    if exc.code not in ('HTTP','INPUT','EVIDENCE','TIMEOUT','LIMIT'):raise
                    # Only optional, independently verified symbols may continue.
                    # Never retry this symbol or reuse a failed worker.
                    broker.renew_failed_worker()
                    audit[key]={'available':False,'reason':'unavailable'}
                except (ValueError,KeyError,TypeError,ArithmeticError):
                    audit[key]={'available':False,'reason':'unavailable'}
            batch._position_quotes={'prices':prices,'observations':audit,
                'policy':digest(canonical(quote.model_dump(mode='json')))}
    finally:broker.close()
