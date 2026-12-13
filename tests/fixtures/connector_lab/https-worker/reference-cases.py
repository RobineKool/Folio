"""Emit normal-contract cases from the existing Python origin, without a listener."""
import argparse
import importlib.util
import json
from pathlib import Path
import tempfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1] / 'source_server.py'
    spec = importlib.util.spec_from_file_location('synthetic_origin_contract', source)
    origin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(origin)
    paths = ['/health', '/assets', '/v1/identity',
             *[f'/v1/holdings?page={n}&limit=2' for n in [1, 2, 3]],
             '/v2/session', *[f'/v2/inventory?index={n}&batch=1' for n in [0, 1, 2, 3]],
             '/not-a-source-route']
    cases = []
    with tempfile.TemporaryDirectory(prefix='folio-synthetic-contract-') as temp:
        state_path = Path(temp) / 'state.json'
        for api in ['v1', 'v2']:
            for web in ['v1', 'v2']:
                for identity in ['same', 'changed']:
                    state_path.write_text(json.dumps({'api': api, 'web': web, 'identity': identity}), encoding='utf-8')
                    handler = origin.handler(state_path)
                    for path in paths:
                        request = object.__new__(handler)
                        request.path = path
                        request.headers = {'X-Readonly-Key': 'SYNTHETIC-API-KEY'}
                        result = {}

                        def capture(status, body, kind='application/json'):
                            result.update(status=status, body=body.decode('utf-8') if isinstance(body, bytes) else body, mime=kind)

                        request.send = capture
                        request.do_GET()
                        cases.append({'path': path, 'env': {'LAB_API_VERSION': api, 'LAB_WEB_VERSION': web,
                                                         'LAB_IDENTITY': identity}, **result})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'reference_cases': len(cases), 'listener_started': False, 'synthetic_only': True}))


if __name__ == '__main__':
    main()
