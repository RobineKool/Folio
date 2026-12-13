"""Historical volatility, never inferred from one snapshot or a quote."""
import math
import statistics
from datetime import date, timedelta


def measure_risk(history, annual_days=252, low=10., high=25., previous=None):
    # Only completed daily returns belong here. Providers normalize corporate actions.
    values = sorted(history, key=lambda x: x['date'])[-367:]
    if values:
        cutoff = (date.fromisoformat(values[-1]['date']) - timedelta(days=365)).isoformat()
        values = [v for v in values if v['date'] >= cutoff]
    returns = []
    for before, after in zip(values, values[1:]):
        gap = (date.fromisoformat(after['date']) - date.fromisoformat(before['date'])).days
        a, b = float(before['value']), float(after['value'])
        if gap <= 0 or gap > (2 if annual_days == 365 else 7) or a <= 0 or b <= 0 or not math.isfinite(a) or not math.isfinite(b):
            continue
        r = math.log(b / a)
        if math.isfinite(r):
            returns.append(r)
    result = {'observations': len(returns), 'annual_days': annual_days, 'volatility': None,
              'level': 'unclassified', 'as_of': values[-1]['date'] if values else None,
              'short_history': len(returns) < (365 if annual_days == 365 else 240)}
    if len(returns) < 60:
        return result
    vol = statistics.stdev(returns) * math.sqrt(annual_days) * 100
    level = 'low' if vol < low else 'medium' if vol < high else 'high'
    # Two percentage points of hysteresis prevent small daily changes flipping labels.
    old = (previous or {}).get('level')
    if old == 'low' and level == 'medium' and vol < low + 2:
        level = old
    elif old == 'medium' and ((level == 'low' and vol >= low - 2) or (level == 'high' and vol < high + 2)):
        level = old
    elif old == 'high' and level == 'medium' and vol >= high - 2:
        level = old
    return {**result, 'volatility': round(vol, 2), 'level': level}
