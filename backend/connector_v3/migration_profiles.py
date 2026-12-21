"""Trusted archive decoders, keyed by historical ID and source protocol.

Zero means native records predating packages. The revision is for the conversion
recipe, independent of app and package releases. No reader is selected by a guest.
"""
from dataclasses import dataclass
from types import ModuleType

from . import migration_binance, migration_bybit, migration_licaitong, migration_usmart


@dataclass(frozen=True)
class Profile:
    reader: ModuleType
    revision: int
    scopes: frozenset[str]
    review: bool = False


PROFILES = {
    **{(migration_usmart.USMART, v): Profile(migration_usmart, 1, frozenset(
        {'desktop_us_equities','desktop_usd_cash','holdings'})) for v in (0,1)},
    **{(migration_licaitong.IDENT, v): Profile(migration_licaitong, 1, frozenset(
        {'holdings','web_holdings'})) for v in (0,1)},
    **{(migration_binance.IDENT, v): Profile(migration_binance, 1, frozenset(
        migration_binance.NATIVE.values()), review=True) for v in (0,1)},
    **{(migration_bybit.IDENT, v): Profile(migration_bybit, 1, migration_bybit.LEGACY_SCOPES)
       for v in (0,2)},
}
