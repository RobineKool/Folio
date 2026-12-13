"""Developer tooling: python -m backend.adapters.cli --help."""
import argparse
import base64
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption
from .package import canonical, digest, build_package, inspect_package, read_json
from .runtime import test_package, parse_rules
from .schema import ImportBatch


def example(ident='dev.example.broker'):
    rules = {'version': 1, 'format': 'text', 'required': ['EXAMPLE BROKER'],
             'fields': {'as_of': {'regex': r'Date: (\d{4}-\d{2}-\d{2})', 'type': 'date'},
                        'account_key': {'regex': r'Account: ([A-Z0-9]+)'}, 'total': {'regex': r'Total USD: ([\d.]+)', 'type': 'decimal'}},
             'table': {'start': 'POSITIONS', 'end': 'END POSITIONS',
                       'row': r'(?P<symbol>[A-Z]+)\s+(?P<quantity>[\d.]+)\s+(?P<value>[\d.]+)', 'ignore': ['EMPTY']},
             'columns': {'symbol': {'field': 'symbol'}, 'name': {'field': 'symbol'}, 'market': 'us_stock',
                         'category': 'stock', 'currency': 'USD', 'quantity': {'field': 'quantity', 'type': 'decimal'}, 'value': {'field': 'value', 'type': 'decimal'}},
             'totals': {'USD': 'total'}, 'empty_pattern': r'POSITIONS\s+EMPTY\s+END POSITIONS'}
    manifest = {'id': ident, 'name': '示例券商', 'author': 'Example Developer', 'version': '1.0.0',
                'description': '合成样本演示；请按真实券商格式修改并验证。', 'license': 'MIT', 'source_url': '',
                'parser': {'kind': 'rules', 'entry': 'rules.json'}, 'capabilities': ['file_pdf', 'mail'],
                'access': [{'data': d, 'purpose': p} for d, p in [('document_text', '读取所选结单全文以识别持仓和对账。'), ('pdf_password', '由主程序解密所选文件，解析器不接触密码。'), ('mail_credentials', '由主程序查询匹配的结单附件。')]],
                'tests': ['tests/example.json']}
    payload = {'text': 'EXAMPLE BROKER\nDate: 2026-01-01\nAccount: SYNTHETIC001\nPOSITIONS\nAAA 2 100\nEND POSITIONS\nTotal USD: 100'}
    expected = ImportBatch.model_validate(parse_rules(rules, payload)).model_dump(mode='json')
    return {'manifest.json': canonical(manifest), 'rules.json': canonical(rules), 'tests/example.json': canonical({'input': payload, 'expected': expected})}


def load_files(directory):
    root = Path(directory).resolve()
    manifest = read_json((root / 'manifest.json').read_bytes())
    names = ['manifest.json', manifest['parser']['entry'], *manifest['tests']]
    if manifest.get('policy_file'):names.append(manifest['policy_file'])
    files = {}
    for name in names:
        path = (root / name).resolve()
        if not path.is_relative_to(root) or path.is_symlink():
            raise ValueError('包文件必须位于项目目录内。')
        files[name] = path.read_bytes()
    return files


def api_example(ident='dev.example.api'):
    policy = {'id': 'dev.example.positions.v1', 'origin': 'https://broker.example', 'version': 1,
              'auth': {'kind': 'header', 'header': 'X-Api-Key'},
              'read_only_basis': '合成接口，仅供模拟测试；真实接口需维护者核验券商文档与权限后签发。',
              'operations': {'summary': {'method': 'GET', 'path': '/v1/summary'},
                             'positions': {'method': 'GET', 'path': '/v1/positions', 'pagination': {'kind': 'page', 'parameter': 'page', 'rows': 'rows', 'total': 'total'}}}}
    rules = {'version': 1, 'format': 'json',
             'fields': {'as_of': {'field': 'summary.date', 'type': 'date'}, 'account_key': {'field': 'summary.account'},
                        'total': {'field': 'summary.totalUSD', 'type': 'decimal'}},
             'table': {'path': 'positions.rows'}, 'columns': read_json(example()['rules.json'])['columns'], 'totals': {'USD': 'total'}, 'empty_field': 'summary.empty'}
    manifest = {'id': ident, 'name': '合成 API 券商示例', 'author': 'Example Developer', 'version': '1.0.0',
                'description': '用于模拟 API 的开发样例；不连接真实券商。', 'license': 'MIT', 'parser': {'kind': 'rules', 'entry': 'rules.json'},
                'capabilities': ['api'], 'api_policy': policy['id'], 'api_policy_hash': digest(canonical(policy)), 'operations': ['summary', 'positions'],
                'access': [{'data': 'api_response', 'purpose': '本机解析完整分页后的账户汇总与持仓。'}, {'data': 'api_credentials', 'purpose': '主程序通过已核验服务的专用请求头认证。'}],
                'tests': ['tests/example.json']}
    payload = {'responses': {'summary': {'date': '2026-01-01T00:00:00+00:00', 'account': 'SYNTHETIC001', 'totalUSD': '100'},
                             'positions': {'rows': [{'symbol': 'AAA', 'quantity': '2', 'value': '100'}], 'complete': True}}}
    expected = ImportBatch.model_validate(parse_rules(rules, payload)).model_dump(mode='json')
    return {'manifest.json': canonical(manifest), 'rules.json': canonical(rules), 'tests/example.json': canonical({'input': payload, 'expected': expected}), 'policy-request.json': canonical(policy)}


def main():
    parser = argparse.ArgumentParser(description='持仓簿适配包开发工具；不读取个人持仓库。')
    commands = parser.add_subparsers(dest='command', required=True)
    init = commands.add_parser('init'); init.add_argument('directory'); init.add_argument('--id', default='dev.example.broker')
    init.add_argument('--kind', choices=['pdf', 'api', 'bybit', 'bybit-accounts'], default='pdf')
    keygen = commands.add_parser('keygen'); keygen.add_argument('path')
    pack = commands.add_parser('pack'); pack.add_argument('directory'); pack.add_argument('--key', required=True); pack.add_argument('--output', required=True)
    test = commands.add_parser('test'); test.add_argument('package')
    validate = commands.add_parser('validate'); validate.add_argument('package')
    index = commands.add_parser('index'); index.add_argument('packages', nargs='+'); index.add_argument('--key', required=True); index.add_argument('--base-url', required=True); index.add_argument('--output', required=True)
    policy = commands.add_parser('policy-sign'); policy.add_argument('policy'); policy.add_argument('--key', required=True); policy.add_argument('--output', required=True)
    simulate = commands.add_parser('simulate'); simulate.add_argument('directory'); simulate.add_argument('--responses',required=True)
    schemas = commands.add_parser('schemas'); schemas.add_argument('directory')
    args = parser.parse_args()
    if args.command == 'init':
        root = Path(args.directory)
        root.mkdir(parents=True, exist_ok=True)
        if args.kind in ('bybit','bybit-accounts'):
            source=Path(__file__).parent/'examples'/args.kind
            files={str(p.relative_to(source)).replace('\\','/'):p.read_bytes() for p in source.rglob('*') if p.is_file()}
            value=read_json(files['manifest.json']);value['id']=args.id;files['manifest.json']=canonical(value)
        else:files=api_example(args.id) if args.kind=='api' else example(args.id)
        for name, content in files.items():
            target = root / name; target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as file: file.write(content)
        print('已生成合成规则、权限声明和样本。')
    elif args.command == 'keygen':
        path = Path(args.path); path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as file:
            file.write(Ed25519PrivateKey.generate().private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
        print('签名私钥已生成；请离线保管，勿提交或加入适配包。')
    elif args.command == 'pack':
        data = build_package(load_files(args.directory), Ed25519PrivateKey.from_private_bytes(Path(args.key).read_bytes()))
        package = inspect_package(data); test_package(package)
        Path(args.output).write_bytes(data)
        print('已验证并签名：' + package['manifest']['id'] + ' ' + package['manifest']['version'])
    elif args.command in ('test', 'validate'):
        package = inspect_package(Path(args.package).read_bytes())
        if args.command == 'test': test_package(package)
        print('通过：' + package['manifest']['id'] + ' ' + package['manifest']['version'])
    elif args.command == 'index':
        key = Ed25519PrivateKey.from_private_bytes(Path(args.key).read_bytes())
        pub = base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
        releases = []
        for path in map(Path, args.packages):
            package = inspect_package(path.read_bytes())
            if package['public_key'] != pub: raise ValueError('所有包必须属于同一签名者。')
            releases.append({'id': package['manifest']['id'], 'version': package['manifest']['version'], 'digest': package['digest'], 'url': args.base_url.rstrip('/') + '/' + path.name})
        Path(args.output).write_bytes(canonical({'releases': releases, 'public_key': pub, 'signature': base64.b64encode(key.sign(canonical(releases))).decode()}))
        print('已生成签名版本索引。')
    elif args.command == 'policy-sign':
        from .policy_archive import validate_policy
        value = read_json(Path(args.policy).read_bytes()); validate_policy(value)
        key = Ed25519PrivateKey.from_private_bytes(Path(args.key).read_bytes())
        public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        Path(args.output).write_bytes(canonical({'policy': value, 'public_key': base64.b64encode(public).decode(), 'signature': base64.b64encode(key.sign(canonical(value))).decode()}))
        print('已签发策略；应用只信任维护者公钥。策略摘要：' + digest(canonical(value)))
    elif args.command=='simulate':
        from .simulate import simulate
        files=load_files(args.directory)
        if not read_json(files['manifest.json']).get('policy_file'):
            files['policy-request.json']=(Path(args.directory)/'policy-request.json').read_bytes()
        print(canonical(simulate(files,read_json(Path(args.responses).read_bytes()))).decode())
    elif args.command=='schemas':
        from .protocol import ImportSet
        from .policy_schema import Policy
        from .schema import Manifest
        root=Path(args.directory);root.mkdir(parents=True,exist_ok=True)
        for name,model in [('manifest',Manifest),('import-set',ImportSet),('policy',Policy)]:
            (root/(name+'.schema.json')).write_bytes(canonical(model.model_json_schema()))
        print('已导出清单、解析协议和策略 JSON Schema。')


if __name__ == '__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8'); sys.stderr.reconfigure(encoding='utf-8')
    try:main()
    except Exception as exc:
        import sys
        from .package import AdapterError
        from pydantic import ValidationError
        paths=[list(e['loc']) for e in exc.errors()] if isinstance(exc,ValidationError) else getattr(exc,'paths',[])
        message=str(exc) if isinstance(exc,AdapterError) else '开发项目校验失败；请检查字段、文件和兼容范围。'
        print(canonical({'error':message,'paths':paths}).decode(),file=sys.stderr)
        sys.exit(1)
