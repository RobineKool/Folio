"""Synthetic preview of the real frontend build at http://127.0.0.1:8799/ (temporary vault, no live clients).

Seeds the same demo portfolio as the prototype: 12 holdings on three platforms plus off-platform cash,
three tag groups, one stale source, one failed sync and one holding whose quantity changed after a
manual cost. Build the frontend first (cd frontend; npm run build). Run from the repository root:
  .venv\\Scripts\\python.exe tests\\preview_abyss.py [--port 8799] [--empty]
"""
from __future__ import annotations

import argparse
import sys
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import create_app  # noqa: E402
from backend.models import Holding, Snapshot  # noqa: E402
from backend.portfolio import save_snapshot  # noqa: E402
from backend.vault import Vault  # noqa: E402

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def h(symbol, name, category, risk, currency, quantity, value, cost=None):
    return Holding(symbol=symbol, name=name, category=category, risk=risk, currency=currency,
                   quantity=quantity, value=value, cost=cost, price_as_of=NOW.isoformat())


def seed(vault, client, empty):
    vault.put('settings', 'fx', {'rates': {'USD': '1.08', 'CNY': '7.70', 'HKD': '8.43', 'SGD': '1.40'}, 'as_of': NOW.date().isoformat()})
    vault.put('job', 'market', {'status': 'success', 'message': '已更新 12 个标的', 'last_success': (NOW - timedelta(minutes=25)).isoformat()})
    if empty:
        return
    stocks = [h('MSFT', '微软', 'stock', 'medium', 'USD', '12', '4920', '4500'), h('AAPL', '苹果', 'stock', 'medium', 'USD', '24', '4440', '4140'),
              h('NVDA', '英伟达', 'stock', 'medium', 'USD', '25', '3125')]
    save_snapshot(vault, Snapshot(source='manual', account='美股账户', as_of=NOW - timedelta(days=1), holdings=stocks))
    save_snapshot(vault, Snapshot(source='manual', account='现金账户', as_of=NOW, holdings=[h('USD', '美元现金', 'cash', 'low', 'USD', '680', '680')]))
    save_snapshot(vault, Snapshot(source='manual', account='现货', as_of=NOW, holdings=[
        h('BTC', '比特币', 'crypto', 'high', 'USD', '0.0612', '5875.20', '5109.20'), h('ETH', '以太坊', 'crypto', 'high', 'USD', '0.85', '2890', '3032.80'),
        h('BNB', 'BNB', 'crypto', 'high', 'USD', '2.1', '1302', '1213.80')]))
    save_snapshot(vault, Snapshot(source='manual', account='Simple Earn', as_of=NOW, holdings=[h('USDT', 'USDT 活期理财', 'stablecoin', 'low', 'USD', '1800', '1800', '1787.60')]))
    save_snapshot(vault, Snapshot(source='manual', account='资产证明', as_of=NOW - timedelta(days=5), holdings=[
        h('NDX-A', '示例纳指 100 联接 A', 'equity_fund', 'medium', 'CNY', '9876.54', '17181.48', '14638.42'),
        h('MMF', '示例货币基金', 'money_fund', 'low', 'CNY', '21032.18', '21032.18', '20882.14'),
        h('BOND-C', '示例中短债 C', 'bond_fund', 'low', 'CNY', '8265.77', '9184.82', '9059.34')]))
    client.post('/api/cash', json={'name': '示例银行', 'currency': 'USD', 'balance': '100', 'as_of': NOW.isoformat()}).raise_for_status()

    # Tag groups and tags, then assignments.
    def change(**body):
        version = client.get('/api/tags').json()['version']
        r = client.post('/api/tags', json={'version': version, **body})
        r.raise_for_status()
        return r.json()
    for name, color in (('投资用途', 'blue'), ('复盘节奏', 'sage'), ('资金性质', 'amber')):
        change(action='create_group', name=name, color=color)
    groups = {g['name']: g['id'] for g in client.get('/api/tags').json()['groups']}
    for group, tags in (('投资用途', ['长期储备', '观察仓']), ('复盘节奏', ['每月核对']), ('资金性质', ['备用金'])):
        for tag in tags:
            change(action='create_tag', group_id=groups[group], name=tag)
    catalog = client.get('/api/tags').json()
    tag_ids = {t['name']: t['id'] for g in catalog['groups'] for t in g['tags']}
    rows = {r['symbol']: r for r in client.get('/api/dashboard?base=USD').json()['holdings']}
    plan = {'MSFT': ['长期储备', '每月核对'], 'AAPL': ['长期储备'], 'NVDA': ['观察仓'], 'BTC': ['长期储备'], 'USDT': ['备用金'], 'NDX-A': ['长期储备'], 'MMF': ['备用金']}
    for symbol, names in plan.items():
        version = client.get('/api/tags').json()['version']
        client.post(f"/api/holdings/{rows[symbol]['id']}/tags", json={'version': version, 'tag_ids': [tag_ids[n] for n in names]}).raise_for_status()

    # NVDA: a manual cost at 25 shares, then a newer snapshot with 30 shares -> 成本待核对.
    nvda = rows['NVDA']
    client.post(f"/api/holdings/{nvda['id']}/cost", json={'snapshot_id': nvda['snapshot_id'], 'cost': '3300', 'cost_mode': 'total'}).raise_for_status()
    stocks[2] = h('NVDA', '英伟达', 'stock', 'medium', 'USD', '30', '3750')
    save_snapshot(vault, Snapshot(source='manual', account='美股账户', as_of=NOW, holdings=stocks))

    # One failed reference rate refresh.
    vault.put('event', uuid.uuid4().hex, {'source': 'fx', 'name': '参考汇率', 'at': (NOW - timedelta(hours=2)).isoformat(), 'status': 'error', 'message': '网络超时，请检查代理后重试。'})


def seed_realized(vault, client):
    """Opt-in journal examples and one unconfirmed partial sale, all synthetic."""
    def position(day, quantity):
        asset = h('TIDE', '远帆科技', 'stock', 'medium', 'USD', quantity, str(quantity * 13.5))
        save_snapshot(vault, Snapshot(source='manual', account='减仓示例', as_of=NOW - timedelta(days=day), holdings=[asset]))

    position(3, 100)
    row = next(h for h in client.get('/api/dashboard').json()['holdings'] if h['symbol'] == 'TIDE')
    client.post('/api/holdings/' + row['id'] + '/cost', json={'snapshot_id': row['snapshot_id'], 'cost': '1000'}).raise_for_status()
    position(0, 60)
    for name, unit, amount, days in [('澄海指数 ETF', 'USD', '526.80', 3), ('北辰科技', 'USD', '-148.50', 9),
                                     ('云岬能源', 'USD', '286', 18), ('松石成长基金', 'CNY', '895.36', 14)]:
        client.post('/api/realized-pnl', json={'id': uuid.uuid4().hex, 'name': name, 'currency': unit,
                    'amount': amount, 'day': (NOW - timedelta(days=days)).date().isoformat()}).raise_for_status()


def main():
    import uvicorn
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8799)
    options = parser.add_mutually_exclusive_group()
    options.add_argument('--empty', action='store_true', help='no holdings, to check empty states')
    options.add_argument('--realized', action='store_true', help='include an example reduction and realized P&L journal')
    args = parser.parse_args()
    scratch = ROOT / 'tmp' / 'frontend-redesign'
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='folio-new-ui-', dir=scratch) as directory:
        vault = Vault(Path(directory), test_key=b'N' * 32)
        with closing(vault.db):
            app = create_app(vault, run_scheduler=False, local_port=args.port, instance_label='新界面预览 · 合成数据')
            with TestClient(app, base_url=f'http://127.0.0.1:{args.port}') as client:
                client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
                seed(vault, client, args.empty)
                if args.realized:
                    seed_realized(vault, client)
            print(f'Synthetic new-interface preview: http://127.0.0.1:{args.port}/', flush=True)
            uvicorn.run(app, host='127.0.0.1', port=args.port, log_level='warning', access_log=False)


if __name__ == '__main__':
    main()
