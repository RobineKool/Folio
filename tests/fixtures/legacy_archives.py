from pathlib import Path


def bybit_203_manifest():
    from backend.adapters.package import read_json, read_signed_archive
    path = Path(__file__).parents[2] / 'packaging/optional/bybit-accounts-2.0.3.folio-adapter'
    return read_json(read_signed_archive(path.read_bytes())['files']['manifest.json'])
