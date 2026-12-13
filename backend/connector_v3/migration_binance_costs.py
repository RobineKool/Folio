"""Decode stored pre-protocol-3 cost references, without acquiring new data.

This compatibility decoder preserves financial references only. It must never
turn the legacy credential hash into a UID, grant or automatic continuation.
Original bases, reports, checkpoints, account IDs and snapshots stay untouched.
"""
from decimal import Decimal
from typing import Literal, Annotated

from pydantic import BaseModel, Field

from ..historical_costs import Member, Pool

SOURCES = ('binance_spot', 'binance_earn', 'binance_funding')


class Flow(BaseModel):
    id: str = Field(max_length=150)
    time: int = Field(ge=0)
    asset: str = Field(pattern=r'^[A-Z0-9]{1,30}$')
    kind: Literal['buy', 'sell', 'reward', 'deposit', 'withdraw', 'unsupported']
    quantity: Decimal = Field(ge=0, allow_inf_nan=False)
    amount: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)
    fee: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)
    fee_asset: str = Field(default='', max_length=30)
    note: str = Field(default='', max_length=200)


class Basis(BaseModel):
    connection: str = Field(pattern=r'^[a-f0-9]{64}$')
    asset: str = Field(pattern=r'^[A-Z0-9]{1,30}$')
    quantity: Decimal = Field(gt=0, allow_inf_nan=False)
    cost: Decimal = Field(ge=0, allow_inf_nan=False)
    currency: Literal['USDT'] = 'USDT'
    through: int = Field(gt=0)
    snapshot_ids: list[str] = Field(min_length=3, max_length=3)
    origin: Literal['confirmed_history', 'manual_pool', 'continued']
    flexible_rewards: dict[str, Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]] = Field(default_factory=dict)
    at: str


class ReviewRow(BaseModel):
    asset: str = Field(pattern=r'^[A-Z0-9]{1,30}$')
    quantity: Decimal = Field(gt=0, allow_inf_nan=False)
    reconstructed_quantity: Decimal = Field(ge=0, allow_inf_nan=False)
    candidate_cost: Decimal | None = Field(ge=0, allow_inf_nan=False)
    currency: Literal['USDT']
    trades: int = Field(ge=0)
    rewards: Decimal = Field(ge=0, allow_inf_nan=False)
    fees: dict[str, Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]]
    reason: str = Field(max_length=2000)
    continued: bool


class CostReport(BaseModel):
    id: str = Field(max_length=100)
    connection: str = Field(pattern=r'^[a-f0-9]{64}$')
    start: int = Field(ge=0)
    through: int = Field(gt=0)
    at: str
    snapshot_ids: list[str] = Field(min_length=3, max_length=3)
    pairs: list[str] = Field(max_length=100)
    rows: list[ReviewRow] = Field(max_length=2000)
    flows: list[Flow] = Field(max_length=100000)


def basis_key(connection, asset):
    return connection + ':' + asset


def decode(records, snapshots):
    selected = [snapshot for snapshot in snapshots if snapshot['source'] in SOURCES]
    result = []
    for raw in records:
        basis = Basis.model_validate(raw)
        relevant = [snapshot for snapshot in selected
            if snapshot.get('summary', {}).get('connection_ref') == basis.connection]
        if ({snapshot['id'] for snapshot in relevant} != set(basis.snapshot_ids) or
                len(relevant) != 3 or {snapshot['source'] for snapshot in relevant} != set(SOURCES)):
            continue
        members = []
        for snapshot in relevant:
            rows = [holding for holding in snapshot['holdings'] if holding['symbol'] == basis.asset]
            if (len(rows) > 1 or rows and rows[0].get('quantity') is None or
                    not snapshot.get('account_id') or not snapshot.get('platform_id')):
                break
            members.append(Member(snapshot_id=snapshot['id'], platform_id=snapshot['platform_id'],
                account_id=snapshot['account_id'], partition_id=snapshot.get('partition_id', 'holdings'),
                allocation_key=snapshot['source'], symbol=basis.asset,
                market=rows[0].get('market', '') if rows else None,
                quantity=Decimal(rows[0]['quantity']) if rows else None))
        else:
            result.append(Pool(reference=basis_key(basis.connection, basis.asset), quantity=basis.quantity,
                cost=basis.cost, currency=basis.currency, members=tuple(members), cost_source='binance_ledger',
                note='已核对的三钱包合并成本，按数量分摊；内部划转不新增本金。Earn 收益按新增现金支出为零处理；这不是税务成本。成本与市值均按当前汇率换算。'))
    return result


def applied_costs(vault, snapshots):
    from ..historical_costs import applied_costs as project
    values = project(decode(vault.all('cost_binance_basis'), snapshots), snapshots)
    return {(snapshot, symbol): value for (snapshot, market, symbol), value in values.items()}
