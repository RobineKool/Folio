"""Declarative statement evidence; platform labels and patterns live in packages.

Pattern evaluation must run inside the bounded extraction/verification worker.
No expression evaluation, imports, filesystem paths or replacement callbacks are
accepted. Host accounting checks reconstruct every returned amount independently.
"""
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
import itertools
import re
import unicodedata
from typing import Literal

from pydantic import Field, model_validator

from .errors import ConnectorError
from .schema import Strict, Name, Batch, Identity, money_string
from .activity_evidence import TextActivityProof, reconstruct_activity


class Capture(Strict):
    pattern: str = Field(min_length=1,max_length=2000)
    group: str = Field(default='value',pattern=r'^[a-z][a-z0-9_]{0,39}$')


class Section(Strict):
    start: str = Field(min_length=1,max_length=150)
    end: str = Field(min_length=1,max_length=150)


class EmptySection(Strict):
    title: str = Field(min_length=1,max_length=150)
    marker: str = Field(min_length=1,max_length=100)
    # Used only when this section is present; an absent optional asset class
    # remains absent. A known nonempty class cannot be silently dropped.
    lookahead: int = Field(default=240,ge=1,le=2000)


class SummaryEquation(Strict):
    """Bounded host-verified linear identity over captured statement summary amounts."""
    terms: dict[Name, Literal[-1, 1]] = Field(min_length=2, max_length=10)
    tolerance: str = '0.02'

    @model_validator(mode='after')
    def valid(self):
        if not ({1, -1} <= set(self.terms.values())):
            raise ValueError('Equation must compare positive and negative terms')
        if money_string(self.tolerance) is None or not Decimal(0) <= Decimal(self.tolerance) <= Decimal('0.02'):
            raise ValueError('Invalid equation tolerance')
        return self


def _resolve_balance_anchor(summary_keys, equations, ledger_signs):
    """Prove every ledger output field reconciles into one independent statement total."""
    fields = list(summary_keys)
    anchors = [k for k in fields if k not in ledger_signs]
    if not anchors:
        raise ValueError('Statement requires an independent total field')
    used = {k for eq in equations for k in eq.terms}
    if used != set(fields):
        raise ValueError('Every summary field must participate in reconciliation')
    m = len(equations)
    tolerances = [Decimal(eq.tolerance) for eq in equations]

    def solve_for(anchor):
        target = [Fraction(ledger_signs[f]) if f in ledger_signs else Fraction(-1 if f == anchor else 0) for f in fields]
        matrix = [[Fraction(eq.terms.get(f, 0)) for eq in equations] + [target[i]] for i, f in enumerate(fields)]
        pivots = []
        row = 0
        for col in range(m):
            pivot = next((r for r in range(row, len(fields)) if matrix[r][col] != 0), None)
            if pivot is None:
                continue
            matrix[row], matrix[pivot] = matrix[pivot], matrix[row]
            factor = matrix[row][col]
            matrix[row] = [v / factor for v in matrix[row]]
            for r in range(len(fields)):
                if r != row and matrix[r][col] != 0:
                    scale = matrix[r][col]
                    matrix[r] = [matrix[r][c] - scale * matrix[row][c] for c in range(m + 1)]
            pivots.append((row, col))
            row += 1
        if any(matrix[r][m] != 0 for r in range(row, len(fields))):
            return False
        pivot_cols = {col for _, col in pivots}
        free_cols = [c for c in range(m) if c not in pivot_cols]
        if len(free_cols) > 4:
            return False
        for free_vals in itertools.product((-1, 0, 1), repeat=len(free_cols)):
            coeffs = [Fraction(0)] * m
            for col, val in zip(free_cols, free_vals):
                coeffs[col] = Fraction(val)
            valid = True
            for r, pcol in pivots:
                val = matrix[r][m] - sum(matrix[r][c] * coeffs[c] for c in free_cols)
                if val not in (-1, 0, 1):
                    valid = False
                    break
                coeffs[pcol] = val
            if not valid:
                continue
            combined_tol = sum((abs(int(c)) * tol for c, tol in zip(coeffs, tolerances)), Decimal(0))
            if combined_tol <= Decimal('0.02'):
                return True
        return False

    for anchor in anchors:
        if solve_for(anchor):
            return anchor
    raise ValueError('Declared equations do not reconcile all holdings, cash and liability fields against one statement total')


from .schema import SecurityRules


class TextPortfolioProof(Strict):
    security: SecurityRules
    kind: Literal['text_portfolio']
    scope: Name
    identity: Capture
    date: Capture
    timezone_minutes: int = Field(default=0,ge=-720,le=840)
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    currency_capture: Capture
    required: list[str] = Field(min_length=1,max_length=20)
    replacements: dict[str,str] = Field(default_factory=dict,max_length=20)
    empty_sections: list[EmptySection] = Field(default_factory=list,max_length=20)
    positions: Section
    row_pattern: str = Field(min_length=1,max_length=4000)
    row_guard: str = Field(min_length=1,max_length=2000)
    empty_marker: str = Field(min_length=1,max_length=100)
    summary: dict[Name,Capture] = Field(min_length=1,max_length=20)
    holdings_total_field: Name = 'securities'
    cash_fields: list[Name] = Field(default_factory=lambda: ['cash'], max_length=10)
    liability_fields: list[Name] = Field(default_factory=lambda: ['debt'], max_length=10)
    equations: list[SummaryEquation] | None = Field(default=None, min_length=1, max_length=10)
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    stock_note: str = Field(default='',max_length=500)
    cash_name: str | None = Field(default=None,min_length=1,max_length=150)
    adjustment_symbol: str = Field(min_length=1,max_length=80)
    rounding_name: str = Field(min_length=1,max_length=150)
    rounding_note: str = Field(max_length=500)
    warnings: list[str] = Field(default_factory=list,max_length=10)
    rounding_warning: str = Field(min_length=1,max_length=500)
    unsettled_warning: str = Field(min_length=1,max_length=500)
    total_tolerance: str = '0.01'
    product_tolerance: str = '0.02'
    net_tolerance: str = '0.02'
    activity: TextActivityProof | None = None

    @model_validator(mode='after')
    def declarations(self):
        if self.positions.start==self.positions.end:raise ValueError('Invalid section')
        if any(not 1<=len(v)<=200 for v in self.required):raise ValueError('Invalid marker')
        if any(not 1<=len(k)<=20 or len(v)>20 for k,v in self.replacements.items()):raise ValueError('Invalid replacement')
        if len(set(e.title for e in self.empty_sections))!=len(self.empty_sections):raise ValueError('Duplicate section')
        if any(not 1<=len(v)<=500 for v in self.warnings):raise ValueError('Invalid warning')
        for value in (self.total_tolerance,self.product_tolerance,self.net_tolerance):
            if money_string(value) is None or not Decimal(0)<=Decimal(value)<=Decimal('0.02'):
                raise ValueError('Invalid reconciliation tolerance')
        if Decimal(self.total_tolerance)>Decimal('0.01'):raise ValueError('Rounding entry exceeds accounting limit')
        if self.equations is None:
            if (set(self.summary) != {'securities', 'cash', 'debt', 'net'}
                    or self.holdings_total_field != 'securities'
                    or self.cash_fields != ['cash'] or self.liability_fields != ['debt']):
                raise ValueError('Custom summary fields require explicit equations')
        else:
            if (len(set(self.cash_fields)) != len(self.cash_fields)
                    or len(set(self.liability_fields)) != len(self.liability_fields)
                    or self.holdings_total_field not in self.summary
                    or set(self.cash_fields) - self.summary.keys()
                    or set(self.liability_fields) - self.summary.keys()
                    or self.holdings_total_field in self.cash_fields
                    or self.holdings_total_field in self.liability_fields
                    or set(self.cash_fields) & set(self.liability_fields)):
                raise ValueError('Invalid summary field bindings')
            if any(set(eq.terms) - self.summary.keys() for eq in self.equations):
                raise ValueError('Equation references undeclared summary field')
            if not any(self.holdings_total_field in eq.terms for eq in self.equations):
                raise ValueError('Holdings total must participate in a summary equation')
            self.balance_anchor()
        if self.cash_fields and not self.cash_name:
            raise ValueError('Cash label required')
        # Compile neither publisher patterns nor substitutions during installation
        # in the server process. The worker validates groups and compilation.
        return self

    def resolved_equations(self):
        if self.equations is not None:
            return self.equations
        return [SummaryEquation(
            terms={'securities': 1, 'cash': 1, 'debt': -1, 'net': -1},
            tolerance=self.net_tolerance,
        )]

    def balance_anchor(self):
        ledger_signs = {
            self.holdings_total_field: 1,
            **{field: 1 for field in self.cash_fields},
            **{field: -1 for field in self.liability_fields},
        }
        return _resolve_balance_anchor(self.summary.keys(), self.resolved_equations(), ledger_signs)


def captures(rule,text):
    pattern=re.compile(rule.pattern,re.M)
    if rule.group not in pattern.groupindex:raise ConnectorError('EVIDENCE')
    found=[]
    for m in pattern.finditer(text):
        if len(found)>=1000:raise ConnectorError('LIMIT')
        found.append(m.group(rule.group))
    return found


def one(rule,text):
    found=captures(rule,text)
    if len(found)!=1 or found[0] is None:raise ConnectorError('EVIDENCE')
    return found[0]


def amount(value):
    if not isinstance(value,str) or len(value)>40 or not re.fullmatch(r'-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?',value):
        raise ConnectorError('EVIDENCE')
    return Decimal(value.replace(',',''))


def section(rule,text):
    if text.count(rule.start)!=1 or text.count(rule.end)!=1:raise ConnectorError('EVIDENCE')
    a=text.index(rule.start)+len(rule.start);b=text.index(rule.end)
    if a>=b:raise ConnectorError('EVIDENCE')
    return text[a:b]


def reconstruct(proof,observation,receipt):
    """Only called in a host-controlled bounded process or synthetic unit test."""
    try:
        spec=TextPortfolioProof.model_validate(proof)
        source=observation['text']
        if not isinstance(source,str) or len(source)>1_000_000:raise ConnectorError('LIMIT')
        text=unicodedata.normalize('NFKC',source)
        for old,new in spec.replacements.items():text=text.replace(old,new)
        if any(v not in text for v in spec.required):raise ConnectorError('EVIDENCE')
        account=one(spec.identity,text);day=one(spec.date,text)
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',day):raise ConnectorError('EVIDENCE')
        stamp=datetime.fromisoformat(day).replace(tzinfo=timezone(timedelta(minutes=spec.timezone_minutes)))
        if captures(spec.currency_capture,text)!=[spec.currency]:raise ConnectorError('EVIDENCE')
        for rule in spec.empty_sections:
            if rule.title not in text:continue
            if text.count(rule.title)!=1:raise ConnectorError('EVIDENCE')
            body=text.split(rule.title,1)[1][:rule.lookahead]
            if rule.marker not in body:raise ConnectorError('EVIDENCE')
        body=section(spec.positions,text)
        pattern=re.compile(spec.row_pattern,re.M);guard=re.compile(spec.row_guard,re.M)
        fields={'symbol','name','currency','quantity','settled','price','value'}
        if set(pattern.groupindex)!=fields:raise ConnectorError('EVIDENCE')
        rows=[]
        for match in pattern.finditer(body):
            if len(rows)>=1000:raise ConnectorError('LIMIT')
            rows.append(match.groupdict())
        count=0
        for match in guard.finditer(body):
            count+=1
            if count>1000:raise ConnectorError('LIMIT')
        if len(rows)!=count or (not rows and spec.empty_marker not in body):raise ConnectorError('EVIDENCE')
        with localcontext() as ctx:
            ctx.prec=80
            values={key:amount(one(rule,text)) for key,rule in spec.summary.items()}
            if min(values.values())<0:raise ConnectorError('EVIDENCE')
            holdings=[];total=Decimal(0);product=Decimal(0);unsettled=False
            for row in rows:
                if row['currency']!=spec.currency:raise ConnectorError('EVIDENCE')
                q,s,p,v=(amount(row[k]) for k in ('quantity','settled','price','value'))
                if min(q,s,p,v)<0:raise ConnectorError('EVIDENCE')
                total+=v;product+=q*p;unsettled|=s!=q
                holdings.append({'symbol':row['symbol'],'name':row['name'],'market':spec.market,'category':spec.security.classify(row['symbol'],q,p,v),'risk':spec.security.risk,
                    'currency':spec.currency,'quantity':format(q,'f'),'settled':format(s,'f'),'price':format(p,'f'),
                    'value':format(v,'f'),'price_as_of':stamp,'note':spec.stock_note})
            holdings_total=values[spec.holdings_total_field]
            difference=holdings_total-total
            if (abs(difference)>Decimal(spec.total_tolerance) or
                abs(holdings_total-product.quantize(Decimal(1).scaleb(-spec.security.value_places),rounding=ROUND_HALF_UP))>Decimal(spec.product_tolerance)):
                raise ConnectorError('EVIDENCE')
            for equation in spec.resolved_equations():
                residual=sum((values[field]*sign for field,sign in equation.terms.items()),Decimal(0))
                if abs(residual)>Decimal(equation.tolerance):
                    raise ConnectorError('EVIDENCE')
            warnings=list(spec.warnings)
            if difference:
                holdings.append({'symbol':spec.adjustment_symbol,'name':spec.rounding_name,'category':'other','currency':spec.currency,
                    'quantity':'1','value':format(difference,'f'),'note':spec.rounding_note})
                warnings.append(spec.rounding_warning)
            cash_total=sum((values[field] for field in spec.cash_fields),Decimal(0))
            debt_total=sum((values[field] for field in spec.liability_fields),Decimal(0))
            anchor=spec.balance_anchor()
            if abs(holdings_total+cash_total-debt_total-values[anchor])>Decimal(spec.net_tolerance):
                raise ConnectorError('EVIDENCE')
            if spec.cash_fields:
                cash=format(cash_total,'f')
                holdings.append({'symbol':'CASH.'+spec.currency,'name':spec.cash_name,'category':'cash','risk':'low','currency':spec.currency,
                    'quantity':cash,'price':'1','value':cash,'price_as_of':stamp})
            if unsettled:warnings.append(spec.unsettled_warning)
            identity=Identity(kind='stable',value=account,evidence=[receipt])
            batch=Batch(scope=spec.scope,kind='quantity_value',as_of=stamp,timestamp_kind='source',holdings=holdings,
                totals={spec.currency:format(holdings_total+cash_total,'f')},
                liabilities={spec.currency:format(debt_total,'f')} if spec.liability_fields else {},
                warnings=warnings,evidence=[receipt],
                empty_evidence=receipt if not holdings else None,
                cost_activity=reconstruct_activity(spec.activity,text,day,spec.market,spec.currency) if spec.activity else None)
            return identity,batch
    except ConnectorError:raise
    except Exception:raise ConnectorError('EVIDENCE') from None
