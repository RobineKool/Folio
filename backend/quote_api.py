"""Trusted public-price extensions. Account packages cannot register code here.

A reader receives an approved symbol and bounded public transport only. The host
owns scheduling, account consent, caches, validation and persistence.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re
from typing import Callable

from .models import now

D = Decimal
UTC = timezone.utc


@dataclass(frozen=True)
class PublicIO:
    get: Callable
    cached: Callable


@dataclass(frozen=True)
class Source:
    market: str
    label: str
    read: Callable[[PublicIO, str], dict]
    history: Callable[[PublicIO, str], list] | None = None
    basis: str = ''
    revision: str = ''


class MarketError(ValueError):
    pass


def positive(value):
    number = D(str(value))
    if not number.is_finite() or number <= 0 or number > D('1e20'):
        raise MarketError('行情数值无效。')
    return number


def stamp(value):
    dt = datetime.fromtimestamp(float(value), UTC)
    if dt > datetime.now(UTC) + timedelta(minutes=10) or dt.year < 1990:
        raise MarketError('行情日期无效。')
    return dt.isoformat()


def quote(price, currency, as_of, source, kind, **extras):
    parsed = datetime.fromisoformat(as_of)
    if parsed.tzinfo is None or parsed > datetime.now(UTC) + timedelta(minutes=10):
        raise MarketError('行情时间无效。')
    if not re.fullmatch('[A-Z]{3,8}', currency):
        raise MarketError('行情币种无效。')
    return {'price': str(positive(price)), 'currency': currency, 'as_of': as_of,
            'fetched_at': now(), 'source': source, 'kind': kind, **extras}
