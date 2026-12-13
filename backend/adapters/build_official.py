"""Build offline official releases using a separately held release signing key."""
import argparse
import base64
import runpy
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from .package import build_package, canonical, digest, inspect_package
from .runtime import run_parser
from .registry import BUNDLED


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--key', required=True)
    parser.add_argument('--wasm', required=True)
    parser.add_argument('--platform', action='append', choices=['usmart', 'licaitong', 'binance'])
    parser.add_argument('--version', default='1.0.0')
    args = parser.parse_args()
    key = Ed25519PrivateKey.from_private_bytes(Path(args.key).read_bytes())
    wasm = Path(args.wasm).read_bytes()
    root = Path(__file__).resolve().parents[2]
    statement = runpy.run_path(str(root / 'tests/test_finance.py'))['statement_text']()
    pages = runpy.run_path(str(root / 'tests/test_licaitong.py'))['certificate_pages']()
    normalized = {'as_of': '2026-01-01T00:00:00+00:00', 'account_key': 'synthetic-binance',
                  'holdings': [{'symbol': 'BTC', 'name': 'Bitcoin', 'currency': 'USD', 'quantity': '1', 'value': '100', 'category': 'crypto'}],
                  'totals': {'USD': '100'}, 'complete': True}
    samples = {'usmart': {'text': statement, 'pages': [statement]}, 'licaitong': {'text': '\n'.join(pages), 'pages': pages},
               'binance': {'responses': {'service': 'spot', 'as_of': '2026-01-01T00:00:00+00:00', 'account': {'balances': [{'asset': 'BTC', 'free': '1', 'locked': '0'}]}}}}
    names = {'usmart': '盈立 SG', 'licaitong': '微信理财通', 'binance': '币安'}
    BUNDLED.mkdir(exist_ok=True)
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    from ..connectors import ALLOWED
    policy = {'id': 'org.folio.binance.v1', 'origin': 'https://api.binance.com', 'auth': {'kind': 'binance_hmac'},
              'operations': {name: {'service': name} for name in ['spot', 'earn', 'funding', 'stocks', 'costs']},
              'endpoints': [{'method': method, 'path': path} for method, path in sorted(ALLOWED)],
              'public_valuation': ['https://api.coinbase.com/v2/prices/USDT-USD/spot'],
              'read_only_basis': '币安官方账户、余额、成交历史和收益历史查询接口；资金钱包 POST 为只读查询。核心强制检查 API Key 仅有读取权限。', 'version': 1}
    trust = canonical({'publisher': digest(pub), 'public_key': base64.b64encode(pub).decode()})
    if (BUNDLED / 'trust.json').exists() and (BUNDLED / 'trust.json').read_bytes() != trust:
        raise ValueError('签名密钥与现有官方发布者不一致。')
    (BUNDLED / 'trust.json').write_bytes(trust)
    for name, sample in samples.items():
        if args.platform and name not in args.platform:
            continue
        access = [('api_response', '解析本账户查询结果。'), ('api_credentials', '主程序向已核验的币安接口进行认证；解析器不接触密钥。')] if name == 'binance' else [
            ('document_text', '解析结单全文，包括可能出现的姓名和账号；仅保留规范化持仓和账户指纹。'),
            ('pdf_password', '由主程序解密结单。'), ('mail_credentials', '由主程序只读获取匹配的结单附件。')]
        manifest = {'id': 'org.folio.' + name, 'name': names[name], 'author': '持仓簿', 'version': args.version, 'description': '本机处理的官方适配包，保留现有已验证资产范围。',
                    'license': 'MIT', 'source_url': '', 'parser': {'kind': 'wasm', 'entry': 'parser.wasm'},
                    'capabilities': ['api'] if name == 'binance' else ['file_pdf', 'mail'],
                    'access': [{'data': d, 'purpose': p} for d, p in access], 'tests': ['tests/golden.json']}
        if name == 'binance':
            manifest.update(api_policy='org.folio.binance.v1', api_policy_hash=digest(canonical(policy)), operations=['spot', 'earn', 'funding', 'stocks', 'costs'], config=[{'key': 'wallet', 'label': '钱包：spot / earn / funding', 'default': 'spot'}])
        package = {'manifest': manifest, 'files': {'parser.wasm': wasm}}
        result = run_parser(package, sample).model_dump(mode='json')
        files = {'manifest.json': canonical(manifest), 'parser.wasm': wasm, 'tests/golden.json': canonical({'input': sample, 'expected': result}),
                 'LICENSE': (root / 'LICENSE').read_bytes(),
                 'THIRD_PARTY_LICENSES.txt': (root / 'backend/adapters/official-src/THIRD_PARTY_LICENSES.txt').read_bytes()}
        if name == 'usmart':
            manifest['min_app'] = '0.3.4'
            manifest['changes'] = '支持正负 0.01 美元的逐行舍入差额，保留原持仓金额；继续核对数量乘价格、汇总及净资产。'
            for case, text, failure in [('negative-rounding', statement.replace('50.00 60.00%', '50.01 60.00%'), False),
                                        ('mismatch', statement.replace('100.01 期末账户', '101.01 期末账户'), True)]:
                path = 'tests/' + case + '.json'
                payload = {'text': text, 'pages': [text]}
                fixture = {'input': payload, 'expect_error': True} if failure else {'input': payload, 'expected': run_parser(package, payload).model_dump(mode='json')}
                files[path] = canonical(fixture)
                manifest['tests'].append(path)
            files['manifest.json'] = canonical(manifest)
        data = build_package(files, key)
        inspect_package(data)
        (BUNDLED / (manifest['id'] + '.folio-adapter')).write_bytes(data)
    if not args.platform or 'binance' in args.platform:
        folder = BUNDLED / 'policies'; folder.mkdir(exist_ok=True)
        (folder / 'binance.json').write_bytes(canonical({'policy': policy, 'public_key': base64.b64encode(pub).decode(), 'signature': base64.b64encode(key.sign(canonical(policy))).decode()}))
    print('所选官方包已构建并签名。发布私钥未写入包。')


if __name__ == '__main__':
    main()
