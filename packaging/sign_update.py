"""Sign a Windows release offline, using the official publisher outside the tree."""
import argparse
import base64
import hashlib
from pathlib import Path
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.updates import APP_VERSION, PUBLIC_KEY, signed_message, installer_name


def sign(path, key):
    if key.resolve(strict=True).is_relative_to(ROOT) or path.name != installer_name(APP_VERSION):
        raise ValueError('Expected external key and current release filename')
    signer = Ed25519PrivateKey.from_private_bytes(key.read_bytes())
    if signer.public_key().public_bytes_raw() != PUBLIC_KEY:
        raise ValueError('Not the pinned Folio publisher')
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream,'sha256').hexdigest()
    signature = signer.sign(signed_message(APP_VERSION,digest))
    Path(str(path)+'.sig').write_bytes(digest.encode()+b' '+base64.b64encode(signature)+b'\n')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('installer',type=Path)
    parser.add_argument('--key',type=Path,required=True)
    args = parser.parse_args()
    sign(args.installer,args.key)
