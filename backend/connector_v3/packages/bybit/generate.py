"""Validate the signed declarations and compile the same proof into the guest."""
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from backend.connector_v3.schema import Manifest
from backend.connector_v3.evidence import validate_method_proofs


def main():
    manifest = Manifest.model_validate_json((HERE / 'manifest.json').read_bytes())
    validate_method_proofs(manifest)
    proof = manifest.methods['api'].proof
    for rule in proof['scopes'].values():
        if len(rule['sources']) != 1 or len(rule['sources'][0]['quantities']) != 1:
            raise ValueError('This guest reads one quantity per inventory.')
    (HERE / 'proof.json').write_text(json.dumps(proof, ensure_ascii=False, indent=2) + '\n',
                                     encoding='utf-8', newline='\r\n')


if __name__ == '__main__':
    main()
