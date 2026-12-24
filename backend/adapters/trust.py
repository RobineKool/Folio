"""Publisher trust is host policy, separate from discovery or package code."""
from pathlib import Path

from .package import AdapterError, read_json
from .schema import version

BUNDLED = Path(__file__).parent / 'bundled'


def policy():
    path = BUNDLED / 'trust.json'
    return read_json(path.read_bytes()) if path.exists() else {}


def official_key():
    return policy().get('publisher')


def check_publisher(ident, publisher):
    trust = policy()
    if ident.startswith('org.folio.') and publisher != trust.get('publisher'):
        raise AdapterError('发布者未获授权。')


def is_retired(ident, release, publisher):
    trust = policy()
    minimum = trust.get('minimum_versions', {}).get(publisher, {}).get(ident)
    return bool(minimum and version(release) < version(minimum))


def check_release(ident, release, publisher):
    check_publisher(ident, publisher)
    if is_retired(ident, release, publisher):
        raise AdapterError('适配包版本已停用，请获取最新签名版本。')
