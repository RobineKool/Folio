"""Declarative reconciliation of trades, cash legs and explicit fees.

Called only from the bounded text-proof worker. All source-language labels,
patterns and business directions are signed package declarations.
"""
from decimal import Decimal, localcontext
import re

from pydantic import Field, model_validator
from .schema import Strict, CostActivity
from .errors import ConnectorError


class LedgerSection(Strict):
    start: str = Field(min_length=1,max_length=150)
    end: str = Field(min_length=1,max_length=150)
    empty: str = Field(min_length=1,max_length=100)
    pattern: str = Field(min_length=1,max_length=4000)
    guard: str = Field(min_length=1,max_length=2000)


class TextActivityProof(Strict):
    trades: LedgerSection
    cash: LedgerSection
    transfers: LedgerSection
    trade_sides: dict[str,str] = Field(min_length=2,max_length=2)
    cash_sides: dict[str,str] = Field(min_length=2,max_length=2)
    totals: dict[str,str] = Field(min_length=3,max_length=3)
    complete_reason: str = Field(min_length=1,max_length=300)
    incomplete_reason: str = Field(min_length=1,max_length=300)

    @model_validator(mode='after')
    def valid(self):
        for mapping in (self.trade_sides,self.cash_sides):
            if set(mapping.values())!={'buy','sell'} or any(not 1<=len(k)<=100 for k in mapping):
                raise ValueError('Invalid directions')
        if set(self.totals)!={'buys','sells','change'} or any(not 1<=len(v)<=2000 for v in self.totals.values()):
            raise ValueError('Invalid totals')
        return self


def reconstruct_activity(spec,text,day,market,currency):
    from .text_evidence import section,amount

    def records(rule,fields):
        body=section(rule,text)
        pattern=re.compile(rule.pattern,re.M)
        if set(pattern.groupindex)!=fields:raise ValueError()
        rows=[]
        for match in pattern.finditer(body):
            if len(rows)>=1000:raise ValueError()
            rows.append(match.groupdict())
        count=sum(1 for _ in re.finditer(rule.guard,body,re.M))
        if count!=len(rows) or (not rows and rule.empty not in body):raise ValueError()
        return rows

    try:
        with localcontext() as ctx:
            ctx.prec=80
            transfers=section(spec.transfers,text)
            if spec.transfers.empty not in transfers or re.search(spec.transfers.guard,transfers,re.M):
                raise ValueError()
            trades=records(spec.trades,{'symbol','side','quantity','price','amount','date'})
            flows=records(spec.cash,{'symbol','side','fee','amount','date'})
            sums={}
            for row in trades:
                if row['date']!=day:raise ValueError()
                q,p,a=(amount(row[k]) for k in ('quantity','price','amount'))
                if min(q,p,a)<=0 or abs(q*p-a)>Decimal('.02'):raise ValueError()
                key=(row['symbol'],spec.trade_sides[row['side']])
                entry=sums.setdefault(key,{'quantity':Decimal(0),'amount':Decimal(0),'fee':Decimal(0),'cash':Decimal(0),'seen':False})
                entry['quantity']+=q;entry['amount']+=a
            for row in flows:
                if row['date']!=day:raise ValueError()
                side=spec.cash_sides[row['side']];key=(row['symbol'],side)
                entry=sums[key];a=amount(row['amount'])
                if row['fee']:
                    if a>0:raise ValueError()
                    entry['fee']-=a;entry['seen']=True
                else:
                    if (side=='buy' and a>=0) or (side=='sell' and a<=0):raise ValueError()
                    entry['cash']+=abs(a)
            if any(not v['seen'] or v['cash']!=v['amount'] for v in sums.values()):raise ValueError()
            if sums:
                totals={}
                for name,pattern in spec.totals.items():
                    parsed=list(re.finditer(pattern,text,re.M))
                    if len(parsed)!=1 or set(parsed[0].re.groupindex)!={'value'}:raise ValueError()
                    totals[name]=amount(parsed[0]['value'])
                buys=sum((v['amount'] for (_,side),v in sums.items() if side=='buy'),Decimal(0))
                sells=sum((v['amount'] for (_,side),v in sums.items() if side=='sell'),Decimal(0))
                fees=sum((v['fee'] for v in sums.values()),Decimal(0))
                if totals!={'buys':buys,'sells':sells,'change':sells-buys-fees}:raise ValueError()
            rows=[dict(market=market,currency=currency,symbol=symbol,side=side,
                       **{k:format(v[k],'f') for k in ('quantity','amount','fee')})
                  for (symbol,side),v in sorted(sums.items())]
            return CostActivity(complete=True,reason=spec.complete_reason,trades=rows)
    except (ValueError,KeyError,TypeError,ArithmeticError,ConnectorError,re.error):
        # Missing activity evidence must not erase verified holdings or create
        # an implicit zero fee. The host cost engine pauses instead.
        return CostActivity(complete=False,reason=spec.incomplete_reason)
