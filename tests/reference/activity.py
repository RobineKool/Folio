from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

D = Decimal


class StatementTrade(BaseModel):
    symbol: str = Field(pattern=r'^[A-Z][A-Z0-9.\-]{0,39}$')
    side: Literal['buy', 'sell']
    quantity: Decimal = Field(gt=0, allow_inf_nan=False)
    amount: Decimal = Field(gt=0, allow_inf_nan=False)
    fee: Decimal = Field(ge=0, allow_inf_nan=False)


class StatementActivity(BaseModel):
    version: Literal[1] = 1
    complete: bool
    reason: str = Field(max_length=300)
    trades: list[StatementTrade] = Field(default_factory=list, max_length=5000)

"""Historical statement-layout parsing; current host receives normalized evidence."""
import re
from collections import defaultdict
from decimal import Decimal

D=Decimal
N = r'(-?[\d,]+(?:\.\d+)?)'

def parse_activity(text, statement_date):
    """Require both trade and cash ledgers, including explicit no-transfer evidence.

    PDF text order places fee summaries after holdings. Match labels, not page order.
    Same-symbol cash rows are reconciled against trade amounts before allocating fees.
    """
    def blocked(reason):
        return StatementActivity(complete=False, reason=reason).model_dump(mode='json')

    def section(start, end):
        if text.count(start) != 1 or text.count(end) != 1:
            raise ValueError()
        return text.split(start, 1)[1].split(end, 1)[0]

    try:
        trades_text = section('股票交易明细', '期权交易明细')
        flows_text = section('资金出入', '证券提存')
        transfers = section('证券提存', '沽空融资利息')
        if '暂无数据' not in transfers or re.search(r'\b(?:USD|HKD|SGD)\b.*\d{4}-\d{2}-\d{2}', transfers):
            return blocked('结单含证券提存，需要核对转入成本或公司行动。')
        trade_pattern = (r'^([A-Z][A-Z0-9.\-]*)[ \t]+.+?[ \t]+美国股票[ \t]+美股[ \t]+'
                         r'(买入|卖出)[ \t]+' + N + r'[ \t]+USD[ \t]+' + N + r'[ \t]+' + N +
                         r'[ \t]+(\d{4}-\d{2}-\d{2})[ \t]+\d{4}-\d{2}-\d{2}[ \t]*$')
        parsed = list(re.finditer(trade_pattern, trades_text, re.M))
        # Any unparsed transaction-like row invalidates cost evidence only.
        if len(parsed) != len(re.findall(r'^\S+[^\n]*\b(?:USD|HKD|SGD)\b[^\n]*\d{4}-\d{2}-\d{2}', trades_text, re.M)):
            return blocked('股票成交行未完整识别；持仓仍可导入，成本待核对。')
        if not parsed and '暂无数据' not in trades_text:
            raise ValueError()
        flow_pattern = r'^(买入股票|卖出股票)(费用)?[ \t]+USD[ \t]+' + N + r'[ \t]+(\d{4}-\d{2}-\d{2})[ \t]+([A-Z][A-Z0-9.\-]*)[^\n]*$'
        flows = list(re.finditer(flow_pattern, flows_text, re.M))
        if len(flows) != len(re.findall(r'^\S+[^\n]*\bUSD\b[^\n]*\d{4}-\d{2}-\d{2}', flows_text, re.M)):
            return blocked('资金明细含尚未支持的业务，无法确认是否影响持仓成本。')
        if not flows and '暂无数据' not in flows_text:
            raise ValueError()
        sums, fees, quantities = defaultdict(D), defaultdict(D), defaultdict(D)
        for m in parsed:
            symbol, side, quantity, price, amount, day = m.groups()
            if day != statement_date:
                raise ValueError()
            key = symbol, 'buy' if side == '买入' else 'sell'
            q, p, a = (D(v.replace(',', '')) for v in (quantity, price, amount))
            if min(q, p, a) <= 0 or abs(q * p - a) > D('.02'):
                raise ValueError()
            quantities[key] += q
            sums[key] += a
        cash = defaultdict(D)
        fee_seen = set()
        for m in flows:
            side, fee, amount, day, symbol = m.groups()
            if day != statement_date:
                raise ValueError()
            key = symbol, 'buy' if side == '买入股票' else 'sell'
            amount = D(amount.replace(',', ''))
            if fee:
                if amount > 0:
                    raise ValueError()
                fees[key] -= amount
                fee_seen.add(key)
            else:
                if (key[1] == 'buy' and amount >= 0) or (key[1] == 'sell' and amount <= 0):
                    raise ValueError()
                cash[key] += abs(amount)
        if dict(cash) != dict(sums) or set(fees) - set(sums):
            raise ValueError()
        if set(sums) - fee_seen:
            return blocked('缺少按标的列示的交易费用；不把缺失费用当作零。')
        if sums:
            def total(label):
                values = re.findall(r'^' + label + r'[ \t]+' + N + r'[ \t]*$', text, re.M)
                if len(values) != 1:
                    raise ValueError()
                return D(values[0].replace(',', ''))
            buys = sum((a for (_, side), a in sums.items() if side == 'buy'), D(0))
            sells = sum((a for (_, side), a in sums.items() if side == 'sell'), D(0))
            if total('总买入金额') != buys or total('总卖出金额') != sells or total('变动金额总计') != sells - buys - sum(fees.values(), D(0)):
                raise ValueError()
        trades = [StatementTrade(symbol=symbol, side=side, quantity=q, amount=sums[symbol, side], fee=fees[symbol, side]) for (symbol, side), q in quantities.items()]
        return StatementActivity(complete=True, reason='成交、逐项费用及结单现金汇总已对平；证券提存为空。', trades=trades).model_dump(mode='json')
    except (ValueError, ArithmeticError):
        return blocked('结单缺少完整成交、费用或证券提存证据，自动成本暂停。')
