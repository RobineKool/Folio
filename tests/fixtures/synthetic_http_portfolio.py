"""Standalone generic HTTP portfolio manifest and receipts for protocol-3 tests.

Independent of every official connector package. All hosts, identities, symbols
and balances are synthetic.
"""
import copy
from datetime import datetime, timezone

from backend.adapters.package import canonical, digest
from backend.connector_v3.runtime import RunOutput
from backend.connector_v3.schema import Manifest

HMAC_AUTH = {
    'kind': 'hmac_sha256',
    'key': 'api_key',
    'secret': 'api_secret',
    'key_header': 'X-SYNTH-KEY',
    'signature_header': 'X-SYNTH-SIGN',
    'signature_parameter': '',
    'timestamp_header': 'X-SYNTH-TIME',
    'timestamp_parameter': '',
    'parts': [
        {'source': 'timestamp', 'value': ''},
        {'source': 'key', 'value': ''},
        {'source': 'literal', 'value': '20000'},
        {'source': 'query', 'value': ''},
    ],
    'digest_encoding': 'hex',
    'clock_recovery': {'error': 'retCode', 'equals': 10002, 'server_time': 'time'},
}

PUBLIC_AUTH = {
    'kind': 'none',
    'key': None,
    'secret': None,
    'key_header': '',
    'signature_header': '',
    'signature_parameter': '',
    'timestamp_header': '',
    'timestamp_parameter': '',
    'parts': [],
    'digest_encoding': 'hex',
    'clock_recovery': None,
}

CURSOR_PARAM = {
    'cursor': {
        'label': '分页游标',
        'description': '',
        'type': 'string',
        'required': False,
        'default': '',
        'choices': [],
        'max_length': 500,
        'minimum': -2147483648,
        'maximum': 2147483647,
    }
}

KNOWN_INSTRUMENTS = {
    sym: {'market': 'crypto', 'symbol': sym, 'category': 'crypto', 'currency': 'USD'}
    for sym in ('BTC', 'ETH', 'SOL', 'USDC', 'USDT')
}


def _cond(field, kind, *, values=(), other='', when_op=None, when_field='', when_values=()):
    return {
        'field': field,
        'kind': kind,
        'values': list(values),
        'other': other,
        'when_operation': when_op,
        'when_field': when_field,
        'when_values': list(when_values),
    }


def _field(path, *, optional=False, kind='scalar'):
    return {'path': path, 'optional': optional, 'kind': kind}


def _op(path, *, auth=None, constants=None, parameters=None, headers=None, fields=None, rows=None, params_schema=None):
    return {
        'capability': 'http.request',
        'purpose': f'合成只读接口 {path}；无真实平台连接。',
        'spec': {
            'origin': 'https://broker.example',
            'path': path,
            'method': 'GET',
            'encoding': 'query',
            'constants': dict(constants or {}),
            'parameters': dict(parameters or {}),
            'headers': dict({'X-SYNTH-WINDOW': '20000'} if headers is None and (auth or HMAC_AUTH)['kind'] != 'none' else (headers or {})),
            'auth': copy.deepcopy(auth or HMAC_AUTH),
            'fields': dict(fields or {}),
            'rows': dict(rows or {}),
            'max_bytes': 2097152,
        },
        'parameters': copy.deepcopy(params_schema or {}),
    }


def _position_op(category, settle=None):
    constants = {'category': category, 'limit': 200}
    if settle:
        constants['settleCoin'] = settle
    return _op(
        '/v1/positions',
        constants=constants,
        parameters={'cursor': 'cursor'},
        fields={'f0': _field('retCode'), 'f1': _field('result.category'), 'cursor': _field('result.nextPageCursor')},
        rows={'items': {'path': 'result.list', 'fields': {'size': _field('size'), 'symbol': _field('symbol')}, 'optional': False, 'max_rows': 1000}},
        params_schema=CURSOR_PARAM,
    )


def _position_rule(category):
    return {
        'rows': 'items',
        'checks': [_cond('f0', 'one_of', values=[0]), _cond('f1', 'one_of', values=[category])],
        'row_checks': [_cond('size', 'zero')],
        'subject': None,
        'cursor_field': 'cursor',
        'cursor_argument': 'cursor',
        'numbered_pages': None,
        'max_pages': 30,
        'unique': ['symbol'],
        'variable_fields': [],
    }


def synthetic_http_manifest_dict():
    """Return a standalone protocol-3 HTTP manifest dict with zero official-package dependency."""
    return {
        'format_version': 2,
        'protocol_version': 3,
        'id': 'dev.synthetic.portfolio',
        'name': '合成只读组合',
        'author': 'Synthetic Test Suite',
        'description': '通用 HTTP 证明与多范围回归测试用合成清单，无真实平台依赖。',
        'license': 'MIT',
        'version': '1.0.0',
        'min_app': '0.6.0',
        'entry': 'connector.wasm',
        'required_host_capabilities': [
            'workflow.v1',
            'http.v1',
            'http.request',
            'http.variable_fields.v1',
            'http.conditional_empty.v1',
            'auth.hmac_sha256.v1',
            'auth.clock.v1',
            'http.quantity_sources.v1',
            'http.instruments.v1',
        ],
        'scopes': {
            'earn_flexible': {'label': '合成活期', 'description': '合成活期本金范围。', 'kind': 'quantity', 'covers': [], 'identity_partition': None},
            'earn_onchain': {'label': '合成质押', 'description': '合成非衍生质押范围。', 'kind': 'quantity', 'covers': [], 'identity_partition': None},
            'fund': {'label': '合成资金', 'description': '合成资金余额范围。', 'kind': 'quantity', 'covers': [], 'identity_partition': None},
            'unified': {'label': '合成统一现货', 'description': '合成无借贷纯现货范围。', 'kind': 'quantity', 'covers': [], 'identity_partition': None},
        },
        'coverage': {},
        'methods': {
            'api': {
                'start_page': '',
                'label': '只读 API',
                'kind': 'api',
                'identity_namespace': 'account',
                'scopes': ['earn_flexible', 'earn_onchain', 'fund', 'unified'],
                'default_scopes': ['fund'],
                'operations': [
                    'account', 'earn_flexible', 'earn_onchain', 'fund', 'identity',
                    'linear_catalog', 'onchain_products', 'positions_inverse',
                    'positions_linear_usdc', 'positions_linear_usdt', 'positions_option', 'unified',
                ],
                'config': {},
                'progress': {'identity': '核对身份', 'reading': '读取并双读核对'},
                'proof': {
                    'kind': 'http_portfolio',
                    'identity_operation': 'identity',
                    'identity_field': 'uid',
                    'identity_checks': [
                        _cond('f0', 'one_of', values=[0]),
                        _cond('read_only', 'one_of', values=[1]),
                    ],
                    'operations': {
                        'account': {
                            'rows': None,
                            'checks': [
                                _cond('f2', 'one_of', values=[0]),
                                _cond('version', 'one_of', values=[5, 6]),
                                _cond('mode', 'one_of', values=['REGULAR_MARGIN', 'ISOLATED_MARGIN']),
                                _cond('f3', 'one_of', values=['OFF']),
                            ],
                            'row_checks': [],
                            'subject': None,
                            'cursor_field': None,
                            'cursor_argument': None,
                            'numbered_pages': None,
                            'max_pages': 1,
                            'unique': [],
                            'variable_fields': [],
                        },
                        'earn_flexible': {
                            'rows': 'items',
                            'checks': [_cond('f0', 'one_of', values=[0])],
                            'row_checks': [_cond('f3', 'one_of', values=[0])],
                            'subject': None,
                            'cursor_field': None,
                            'cursor_argument': None,
                            'numbered_pages': None,
                            'max_pages': 1,
                            'unique': ['product'],
                            'variable_fields': [],
                        },
                        'earn_onchain': {
                            'rows': 'items',
                            'checks': [_cond('f0', 'one_of', values=[0])],
                            'row_checks': [
                                _cond('f4', 'one_of', values=[0]),
                                _cond('f5', 'one_of', values=['Active']),
                                _cond('f6', 'one_of', values=['']),
                                _cond('f7', 'one_of', values=['']),
                            ],
                            'subject': None,
                            'cursor_field': None,
                            'cursor_argument': None,
                            'numbered_pages': None,
                            'max_pages': 1,
                            'unique': ['position'],
                            'variable_fields': [],
                        },
                        'fund': {
                            'rows': 'items',
                            'checks': [
                                _cond('f1', 'one_of', values=[0]),
                                _cond('account_type', 'one_of', values=['FUND']),
                            ],
                            'row_checks': [],
                            'subject': 'f2',
                            'cursor_field': None,
                            'cursor_argument': None,
                            'numbered_pages': None,
                            'max_pages': 1,
                            'unique': ['coin'],
                            'variable_fields': [],
                        },
                        'linear_catalog': {
                            'rows': 'items',
                            'checks': [_cond('f0', 'one_of', values=[0])],
                            'row_checks': [_cond('settle', 'one_of', values=['USDT', 'USDC'])],
                            'subject': None,
                            'cursor_field': 'cursor',
                            'cursor_argument': 'cursor',
                            'numbered_pages': None,
                            'max_pages': 30,
                            'unique': ['symbol'],
                            'variable_fields': [],
                        },
                        'onchain_products': {
                            'rows': 'items',
                            'checks': [_cond('f0', 'one_of', values=[0])],
                            'row_checks': [],
                            'subject': None,
                            'cursor_field': None,
                            'cursor_argument': None,
                            'numbered_pages': None,
                            'max_pages': 1,
                            'unique': ['product'],
                            'variable_fields': [],
                        },
                        'positions_inverse': _position_rule('inverse'),
                        'positions_linear_usdc': _position_rule('linear'),
                        'positions_linear_usdt': _position_rule('linear'),
                        'positions_option': _position_rule('option'),
                        'unified': {
                            'rows': 'items',
                            'checks': [
                                _cond('f0', 'one_of', values=[0]),
                                _cond('f1', 'one_of', values=[1]),
                                _cond('f2', 'one_of', values=['UNIFIED']),
                                _cond('f3', 'zero', when_op='account', when_field='mode', when_values=['REGULAR_MARGIN']),
                                _cond('f4', 'zero', when_op='account', when_field='mode', when_values=['REGULAR_MARGIN']),
                                _cond('f5', 'zero', when_op='account', when_field='mode', when_values=['REGULAR_MARGIN']),
                                _cond('f6', 'equal_decimal', other='f7', when_op='account', when_field='mode', when_values=['REGULAR_MARGIN']),
                            ],
                            'row_checks': [
                                _cond('f2', 'zero'),
                                _cond('f3', 'zero'),
                                _cond('f4', 'zero', when_op='account', when_field='mode', when_values=['REGULAR_MARGIN']),
                                _cond('f4', 'zero_or_empty', when_op='account', when_field='mode', when_values=['ISOLATED_MARGIN']),
                                _cond('f5', 'zero'),
                                _cond('f6', 'zero'),
                                _cond('f7', 'zero'),
                                _cond('f8', 'zero'),
                                _cond('f9', 'zero'),
                                _cond('f10', 'zero'),
                                _cond('f11', 'equal_decimal', other='quantity'),
                            ],
                            'subject': None,
                            'cursor_field': None,
                            'cursor_argument': None,
                            'numbered_pages': None,
                            'max_pages': 1,
                            'unique': ['coin'],
                            'variable_fields': ['f6', 'f7'],
                        },
                    },
                    'scopes': {
                        'earn_flexible': {
                            'evidence': ['earn_flexible'],
                            'sources': [{'operation': 'earn_flexible', 'symbol': 'coin', 'quantities': ['quantity'], 'catalog': None}],
                            'aggregate': True,
                            'market': 'crypto',
                            'unknown_market': 'unmapped_synthetic',
                            'category': 'crypto',
                            'warnings': ['合成活期仅计本金。'],
                            'instruments': copy.deepcopy(KNOWN_INSTRUMENTS),
                            'unknown_currency': 'USD',
                        },
                        'earn_onchain': {
                            'evidence': ['earn_onchain', 'onchain_products'],
                            'sources': [{
                                'operation': 'earn_onchain',
                                'symbol': 'coin',
                                'quantities': ['quantity'],
                                'catalog': {
                                    'operation': 'onchain_products',
                                    'key': 'product',
                                    'row_key': 'product',
                                    'symbol': 'coin',
                                    'checks': [
                                        _cond('category', 'one_of', values=['OnChain']),
                                        _cond('swap', 'one_of', values=['']),
                                        _cond('reward', 'one_of', values=['Simple', 'Compound']),
                                    ],
                                },
                            }],
                            'aggregate': True,
                            'market': 'crypto',
                            'unknown_market': 'unmapped_synthetic',
                            'category': 'crypto',
                            'warnings': ['合成质押仅计非衍生本金。'],
                            'instruments': copy.deepcopy(KNOWN_INSTRUMENTS),
                            'unknown_currency': 'USD',
                        },
                        'fund': {
                            'evidence': ['fund'],
                            'sources': [{'operation': 'fund', 'symbol': 'coin', 'quantities': ['quantity'], 'catalog': None}],
                            'aggregate': False,
                            'market': 'crypto',
                            'unknown_market': 'unmapped_synthetic',
                            'category': 'crypto',
                            'warnings': [],
                            'instruments': copy.deepcopy(KNOWN_INSTRUMENTS),
                            'unknown_currency': 'USD',
                        },
                        'unified': {
                            'evidence': ['account', 'linear_catalog', 'positions_linear_usdt', 'positions_linear_usdc', 'positions_inverse', 'positions_option', 'unified'],
                            'sources': [{'operation': 'unified', 'symbol': 'coin', 'quantities': ['quantity'], 'catalog': None}],
                            'aggregate': False,
                            'market': 'crypto',
                            'unknown_market': 'unmapped_synthetic',
                            'category': 'crypto',
                            'warnings': ['合成纯现货范围。'],
                            'instruments': copy.deepcopy(KNOWN_INSTRUMENTS),
                            'unknown_currency': 'USD',
                        },
                    },
                    'repeat_inventory': True,
                },
                'browser': None,
            }
        },
        'operations': {
            'account': _op(
                '/v1/account/info',
                fields={'mode': _field('result.marginMode'), 'version': _field('result.unifiedMarginStatus'), 'f2': _field('retCode'), 'f3': _field('result.spotHedgingStatus')},
            ),
            'earn_flexible': _op(
                '/v1/earn/position',
                constants={'category': 'FlexibleSaving'},
                fields={'f0': _field('retCode')},
                rows={'items': {'path': 'result.list', 'fields': {'coin': _field('coin'), 'product': _field('productId'), 'quantity': _field('amount'), 'f3': _field('freezeDetails', kind='length')}, 'optional': False, 'max_rows': 1000}},
            ),
            'earn_onchain': _op(
                '/v1/earn/position',
                constants={'category': 'OnChain'},
                fields={'f0': _field('retCode')},
                rows={'items': {'path': 'result.list', 'fields': {
                    'coin': _field('coin'), 'position': _field('id'), 'product': _field('productId'), 'quantity': _field('amount'),
                    'f4': _field('freezeDetails', kind='length'), 'f5': _field('status'), 'f6': _field('estimateStakeTime'), 'f7': _field('estimateRedeemTime'),
                }, 'optional': False, 'max_rows': 1000}},
            ),
            'fund': _op(
                '/v1/asset/coins-balance',
                constants={'accountType': 'FUND', 'withBonus': '0'},
                fields={'account_type': _field('result.accountType'), 'f1': _field('retCode'), 'f2': _field('result.memberId')},
                rows={'items': {'path': 'result.balance', 'fields': {'coin': _field('coin'), 'quantity': _field('walletBalance')}, 'optional': False, 'max_rows': 1000}},
            ),
            'identity': _op(
                '/v1/user/api-info',
                fields={'f0': _field('retCode'), 'uid': _field('result.userID'), 'read_only': _field('result.readOnly')},
            ),
            'linear_catalog': _op(
                '/v1/market/instruments',
                auth=PUBLIC_AUTH,
                constants={'category': 'linear', 'limit': 500},
                parameters={'cursor': 'cursor'},
                fields={'f0': _field('retCode'), 'cursor': _field('result.nextPageCursor')},
                rows={'items': {'path': 'result.list', 'fields': {'settle': _field('settleCoin'), 'symbol': _field('symbol')}, 'optional': False, 'max_rows': 5000}},
                params_schema=CURSOR_PARAM,
            ),
            'onchain_products': _op(
                '/v1/earn/product',
                auth=PUBLIC_AUTH,
                constants={'category': 'OnChain'},
                fields={'f0': _field('retCode')},
                rows={'items': {'path': 'result.list', 'fields': {
                    'category': _field('category'), 'coin': _field('coin'), 'product': _field('productId'),
                    'reward': _field('rewardDistributionType'), 'swap': _field('swapCoin'),
                }, 'optional': False, 'max_rows': 1000}},
            ),
            'positions_inverse': _position_op('inverse'),
            'positions_linear_usdc': _position_op('linear', 'USDC'),
            'positions_linear_usdt': _position_op('linear', 'USDT'),
            'positions_option': _position_op('option'),
            'unified': _op(
                '/v1/account/wallet-balance',
                constants={'accountType': 'UNIFIED'},
                fields={
                    'f0': _field('retCode'), 'f1': _field('result.list', kind='length'), 'f2': _field('result.list.0.accountType'),
                    'f3': _field('result.list.0.totalPerpUPL'), 'f4': _field('result.list.0.totalInitialMargin'),
                    'f5': _field('result.list.0.totalMaintenanceMargin'), 'f6': _field('result.list.0.totalEquity'),
                    'f7': _field('result.list.0.totalWalletBalance'),
                },
                rows={'items': {'path': 'result.list.0.coin', 'fields': {
                    'coin': _field('coin'), 'quantity': _field('walletBalance'),
                    'f2': _field('borrowAmount'), 'f3': _field('spotBorrow'), 'f4': _field('accruedInterest'),
                    'f5': _field('bonus'), 'f6': _field('unrealisedPnl'), 'f7': _field('totalOrderIM'),
                    'f8': _field('totalPositionIM'), 'f9': _field('totalPositionMM'),
                    'f10': _field('spotHedgingQty'), 'f11': _field('equity'),
                }, 'optional': False, 'max_rows': 1000}},
            ),
        },
        'credentials': {
            'api_key': {'label': 'API Key', 'description': '合成只读 API Key。'},
            'api_secret': {'label': 'API Secret', 'description': '合成只读 API Secret。'},
        },
        'software': [],
        'tests': ['tests/synthetic.json'],
        'source_url': '',
        'update_url': None,
        'changes': '独立通用 HTTP 合成测试清单。',
    }


def _projected_responses(*, isolated=False, empty_fund=False):
    coin = {
        'coin': 'BTC', 'quantity': '0.2', 'f2': '0', 'f3': '0',
        'f4': '' if isolated else '0',
        'f5': '0', 'f6': '0', 'f7': '0', 'f8': '0', 'f9': '0', 'f10': '0', 'f11': '0.2',
    }
    return {
        'identity': {'f0': 0, 'uid': 123456, 'read_only': 1},
        'account': {'mode': 'ISOLATED_MARGIN' if isolated else 'REGULAR_MARGIN', 'version': 5, 'f2': 0, 'f3': 'OFF'},
        'fund': {'account_type': 'FUND', 'f1': 0, 'f2': '123456', 'items': [] if empty_fund else [{'coin': 'USDT', 'quantity': '100'}]},
        'unified': {
            'f0': 0, 'f1': 1, 'f2': 'UNIFIED',
            'f3': '0', 'f4': '' if isolated else '0', 'f5': '' if isolated else '0',
            'f6': '10000', 'f7': '10000', 'items': [coin],
        },
        'earn_flexible': {'f0': 0, 'items': [
            {'coin': 'USDT', 'product': '101', 'quantity': '200', 'f3': 0},
            {'coin': 'USDT', 'product': '102', 'quantity': '50', 'f3': 0},
        ]},
        'earn_onchain': {'f0': 0, 'items': [
            {'coin': 'ETH', 'position': 'pos-1', 'product': '201', 'quantity': '1.2', 'f4': 0, 'f5': 'Active', 'f6': '', 'f7': ''},
        ]},
        'onchain_products': {'f0': 0, 'items': [
            {'category': 'OnChain', 'coin': 'ETH', 'product': '201', 'reward': 'Simple', 'swap': ''},
        ]},
        'linear_catalog': {'f0': 0, 'cursor': '', 'items': [
            {'settle': 'USDT', 'symbol': 'BTCUSDT'},
            {'settle': 'USDC', 'symbol': 'BTCPERP'},
        ]},
        'positions_inverse': {'f0': 0, 'f1': 'inverse', 'cursor': '', 'items': []},
        'positions_linear_usdc': {'f0': 0, 'f1': 'linear', 'cursor': '', 'items': []},
        'positions_linear_usdt': {'f0': 0, 'f1': 'linear', 'cursor': '', 'items': []},
        'positions_option': {'f0': 0, 'f1': 'option', 'cursor': '', 'items': []},
    }


def synthetic_http_output(name='all'):
    """Construct an independent (Manifest, RunOutput) pair for generic HTTP evidence tests."""
    manifest = Manifest.model_validate(synthetic_http_manifest_dict())
    isolated = name == 'isolated-empty-interest'
    empty_fund = name == 'empty'
    scopes = ['earn_flexible', 'earn_onchain', 'fund', 'unified'] if name == 'all' else ['unified'] if isolated else ['fund']
    proof = manifest.methods['api'].proof
    required = sorted({op for s in scopes for op in proof['scopes'][s]['evidence']})
    responses = _projected_responses(isolated=isolated, empty_fund=empty_fund)
    at = datetime.now(timezone.utc).isoformat()
    receipts = {}

    def record(op_name):
        ref = 'r' + str(len(receipts) + 1)
        data = copy.deepcopy(responses[op_name])
        args = {'cursor': ''} if 'cursor' in manifest.operations[op_name].parameters else {}
        receipts[ref] = {
            'operation': op_name,
            'arguments': args,
            'data': {'response': data, 'response_hash': digest(canonical(data))},
            'complete': False,
            'empty': False,
            'at': at,
        }
        return ref

    first_id = record('identity')
    round_refs = [{}, {}]
    for rnd in range(2):
        for op_name in required:
            round_refs[rnd][op_name] = record(op_name)
    last_id = record('identity')

    scope_holdings = {
        'earn_flexible': [{'market': 'crypto', 'symbol': 'USDT', 'name': 'USDT', 'category': 'crypto', 'currency': 'USD', 'quantity': '250'}],
        'earn_onchain': [{'market': 'crypto', 'symbol': 'ETH', 'name': 'ETH', 'category': 'crypto', 'currency': 'USD', 'quantity': '1.2'}],
        'fund': [] if empty_fund else [{'market': 'crypto', 'symbol': 'USDT', 'name': 'USDT', 'category': 'crypto', 'currency': 'USD', 'quantity': '100'}],
        'unified': [{'market': 'crypto', 'symbol': 'BTC', 'name': 'BTC', 'category': 'crypto', 'currency': 'USD', 'quantity': '0.2'}],
    }
    batches = []
    for scope in scopes:
        refs = [round_refs[1][op] for op in proof['scopes'][scope]['evidence']]
        holdings = scope_holdings[scope]
        batches.append({
            'scope': scope,
            'kind': 'quantity',
            'as_of': at,
            'timestamp_kind': 'retrieved',
            'holdings': holdings,
            'evidence': refs,
            'empty_evidence': refs[-1] if not holdings else None,
            'warnings': list(proof['scopes'][scope]['warnings']),
        })
    result = {'identity': {'kind': 'stable', 'value': '123456', 'evidence': [first_id, last_id]}, 'batches': batches}
    return manifest, RunOutput('synthetic', 'a' * 64, 'b' * 64, result, receipts, False, 'api', at)
