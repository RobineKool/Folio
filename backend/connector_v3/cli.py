"""python -m backend.connector_v3.cli --help (offline development only)."""
import argparse
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption

from ..adapters.schema import APP_VERSION
from ..adapters.package import build_package, canonical
from .errors import ConnectorError
from .package import inspect_package, known_host_capabilities, permission_digest, validate_declarations
from .runtime import RunContext
from .schema import WireManifest, Step
from .http import HttpSpec
from .http_evidence import HttpPortfolioProof
from .baselines import BaselineObservation
from .tooling import load_files, test_package
from .scaffold import TEMPLATES, create_project
from .sdk_errors import SdkError
from .sdk_compare import compare_packages


def main(argv=None):
    parser = argparse.ArgumentParser(description='协议 3 离线 SDK；不会读取个人数据或访问平台。')
    commands = parser.add_subparsers(dest='command',required=True)
    init = commands.add_parser('init',help='创建独立 Rust 源项目；目标目录必须尚不存在。')
    init.add_argument('directory'); init.add_argument('--template',choices=TEMPLATES,default='statement')
    init.add_argument('--id',required=True,dest='package_id'); init.add_argument('--name',required=True)
    init.add_argument('--author',default='Independent Developer')
    keygen = commands.add_parser('keygen'); keygen.add_argument('path')
    pack = commands.add_parser('pack'); pack.add_argument('directory'); pack.add_argument('--key',required=True); pack.add_argument('--output',required=True)
    validate = commands.add_parser('validate'); validate.add_argument('package'); validate.add_argument('--host-version',default=APP_VERSION)
    test = commands.add_parser('test'); test.add_argument('package')
    compare = commands.add_parser('diff',help='离线比较两个签名包的发布者、版本及授权变化。')
    compare.add_argument('previous'); compare.add_argument('candidate'); compare.add_argument('--host-version',default=APP_VERSION)
    schemas = commands.add_parser('schemas'); schemas.add_argument('directory')
    args = parser.parse_args(argv)
    if args.command == 'diff':
        before=inspect_package(Path(args.previous).read_bytes());after=inspect_package(Path(args.candidate).read_bytes())
        print(canonical(compare_packages(before,after,host_version=args.host_version)).decode())
        return
    if args.command == 'init':
        print(canonical(create_project(args.directory,template=args.template,package_id=args.package_id,
            name=args.name,author=args.author)).decode())
        return
    if args.command == 'keygen':
        # Explicit path; exclusive creation prevents accidental replacement of a publisher identity.
        with Path(args.path).open('xb') as out:
            out.write(Ed25519PrivateKey.generate().private_bytes(Encoding.Raw,PrivateFormat.Raw,NoEncryption()))
        print('开发签名密钥已生成。请勿提交或装入包内。')
        return
    if args.command == 'schemas':
        root = Path(args.directory); root.mkdir(parents=True,exist_ok=True)
        for name,model in [('manifest',WireManifest),('step',Step),('context',RunContext),('http',HttpSpec),('http-portfolio',HttpPortfolioProof),('position-baseline',BaselineObservation)]:
            (root/(name+'.schema.json')).write_bytes(canonical(model.model_json_schema()))
        print('已导出协议 JSON Schema。')
        return
    if args.command == 'pack':
        key_path = Path(args.key).resolve(strict=True)
        if key_path.is_relative_to(Path(args.directory).resolve(strict=True)):
            raise ConnectorError('PACKAGE')
        data = build_package(load_files(args.directory),Ed25519PrivateKey.from_private_bytes(key_path.read_bytes()))
        package = inspect_package(data)
        manifest,_ = package.contents()
        validate_declarations(manifest, host_capabilities=known_host_capabilities())
        test_package(package)
        with Path(args.output).open('xb') as out:
            out.write(data)
    else:
        package = inspect_package(Path(args.package).read_bytes(),host_version=getattr(args,'host_version',None))
        manifest,_ = package.contents()
        if args.command == 'validate':
            validate_declarations(manifest, host_capabilities=known_host_capabilities())
        if args.command == 'test':
            print(canonical(test_package(package)).decode())
    # No source payload, state or identity values in CLI diagnostics.
    print(canonical({'id':manifest.id,'version':manifest.version,'publisher':package.publisher,
        'digest':package.digest,'permissions':permission_digest(manifest),'development_only':True}).decode())


def report_error(exc):
    if isinstance(exc,SdkError):
        print(canonical({'diagnostic':exc.diagnostic}).decode(),file=sys.stderr)
    code = exc.code if isinstance(exc,ConnectorError) else 'INPUT'
    print(str(ConnectorError(code)),file=sys.stderr)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8'); sys.stderr.reconfigure(encoding='utf-8')
    try:
        main()
    except Exception as exc:
        report_error(exc)
        sys.exit(1)
