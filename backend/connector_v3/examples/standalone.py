"""Sign an independent, synthetic platform using the compiled API SDK example.

Run from the source root via python -m backend.connector_v3.examples.standalone.
The disposable publisher is for offline exercises only.
"""
import argparse
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ...adapters.package import build_package, canonical, read_json
from ..package import inspect_package
from ..tooling import load_files, test_package as replay


def build(ident='dev.harbor.reserve'):
    if ident.startswith('org.folio.'):
        raise ValueError('Reserved publisher namespace')
    files = load_files(Path(__file__).parent / 'api')
    manifest = read_json(files['manifest.json'])
    manifest.update(id=ident, name='海港模拟账户', author='Folio SDK 示例',
                    description='仅用于离线验证，合成地址不连接任何实际交易平台。')
    # Never relabel unknown source codes as tradeable instruments.
    inventory = manifest['methods']['api']['proof']['scopes']['holdings']
    inventory['unknown_currency'] = 'USD'
    manifest['scopes']['holdings']['label'] = '储备账户（美元）'
    manifest['methods']['api']['label'] = '核对储备余额'
    files['manifest.json'] = canonical(manifest)
    data = build_package(files, Ed25519PrivateKey.generate())
    inspect_package(data)
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('destination', type=Path)
    parser.add_argument('--id', default='dev.harbor.reserve')
    args = parser.parse_args()
    data = build(args.id)
    results = replay(inspect_package(data))
    with args.destination.open('xb') as out:
        out.write(data)
    print(args.id, len(results), 'offline cases checked')


if __name__ == '__main__':
    main()
