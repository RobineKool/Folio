"""Frozen native account identifiers. No plugin can extend this map."""
from typing import Literal

LEGACY_ALIASES = {'binance': 'org.folio.binance', 'usmart': 'org.folio.usmart', 'licaitong': 'org.folio.licaitong'}
PLATFORMS = {'binance': '币安', 'usmart': '盈立 SG', 'licaitong': '微信理财通'}
SHARED_API = 'binance'
SHARED_MAIL = 'usmart_mail'
COST_TABLES = ('cost_binance_basis','cost_basis_history','cost_report','cost_report_history')
HISTORY_TABLES = ('baseline', *COST_TABLES)
JOBS = {
    SHARED_API: ('binance_spot', 'binance_earn', 'binance_funding', 'binance_stocks', 'binance_costs'),
    'usmart': (SHARED_MAIL, 'usmart_desktop', 'usmart_desktop_cash'),
    'licaitong': ('licaitong_mail', 'licaitong_web'),
}
SECRETS = {SHARED_API: (SHARED_API,), 'usmart': ('usmart_desktop','usmart_desktop_cash'),
           'licaitong': ('licaitong_web',)}
MAIL_FIELDS = {'usmart': 'pdf_password', 'licaitong': 'licaitong_pdf_password'}
JOB_IDS = frozenset(key for tasks in JOBS.values() for key in tasks)
ACCOUNT_KEYS = (*SECRETS['usmart'], *SECRETS['licaitong'])
RESERVED = (*ACCOUNT_KEYS, SHARED_API)
Builtin = Literal['binance', 'licaitong_web', 'usmart_desktop_cash']


def platform_for(source):
    return SHARED_API if source in JOBS[SHARED_API] else source


def retire_native(vault, ident, *, uninstall):
    """Only pause and clear the precise records owned by this archived source."""
    platform = next((k for k, v in LEGACY_ALIASES.items() if v == ident), None)
    for key in JOBS.get(platform, ()):
        config = vault.get('config', key)
        if config is not None:
            config.setdefault('schedule', {})['mode'] = 'off'
            vault.put('config', key, config)
    if not uninstall:
        return
    for key in SECRETS.get(platform, ()):
        vault.delete('secret', key)
    field = MAIL_FIELDS.get(platform)
    if field:
        mail = vault.get('secret', 'mail', {})
        if field in mail:
            mail.pop(field)
            vault.put('secret', 'mail', mail)


def validate_cost_record(record):
    if record['kind'] in ('cost_binance_basis', 'cost_basis_history'):
        from .connector_v3.migration_binance_costs import Basis, basis_key
        if record['kind'] == 'cost_binance_basis':
            basis = Basis.model_validate(record['value'])
            if basis_key(basis.connection, basis.asset) != record['id']:
                raise ValueError()
        else:
            Basis.model_validate(record['value']['next'])
            if record['value']['previous'] is not None:
                Basis.model_validate(record['value']['previous'])
    if record['kind'] in ('cost_report', 'cost_report_history'):
        from .connector_v3.migration_binance_costs import CostReport
        CostReport.model_validate(record['value'])
