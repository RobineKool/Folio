"""Offline SDK replay. Never opens the vault or imports a live capability broker."""
from pathlib import Path
import copy

from .authorization import Authorization
from .broker import Simulator
from .errors import ConnectorError
from .package import permission_digest
from .runtime import RunContext, run
from .schema import WireManifest, Result
from .sdk_errors import SdkError
from ..adapters.package import read_json


def load_files(directory):
    root = Path(directory).resolve(strict=True)
    manifest_path = root / 'manifest.json'
    if manifest_path.is_symlink():
        raise ConnectorError('PACKAGE')
    manifest = WireManifest.model_validate(read_json(manifest_path.read_bytes()))
    files = {}
    notices=[name for name in ('LICENSE','THIRD_PARTY_LICENSES.txt') if (root/name).exists()]
    for name in ['manifest.json', manifest.entry, *manifest.tests, *notices]:
        raw_path = root / name
        path = raw_path.resolve(strict=True)
        if not path.is_relative_to(root) or raw_path.is_symlink():
            raise ConnectorError('PACKAGE')
        files[name] = path.read_bytes()
    return files


def replay(package, fixture):
    try:
        if (not isinstance(fixture,dict) or set(fixture) - {'context','transcript','expected','error','desktop_navigation','browser_actions'}
                or ('expected' in fixture) == ('error' in fixture) or not isinstance(fixture.get('transcript'),list)
                or any(type(fixture.get(n,False)) is not bool for n in ('desktop_navigation','browser_actions'))):
            raise ValueError('Invalid fixture')
        manifest,_ = package.contents()
        context = RunContext.model_validate(fixture['context'])
        grant = Authorization.accept(package, accepted_digest=package.digest,
            accepted_permissions=permission_digest(manifest), connection_id=context.connection_id,
            account_id=context.account_id, method=context.method, scopes=context.scopes,
            desktop_navigation=fixture.get('desktop_navigation',False),browser_actions=fixture.get('browser_actions',False))
    except Exception:
        raise SdkError('TEST',stage='replay_fixture',reason='fixture',completed_operations=0) from None
    broker = Simulator(fixture['transcript'], frozenset(manifest.required_host_capabilities)|frozenset(o.capability for o in manifest.operations.values()))
    try:
        output = run(package,grant,context,broker)
    except ConnectorError as exc:
        if fixture.get('error') != exc.code or len(broker.calls) != len(broker.transcript):
            raise SdkError('TEST',stage='replay_run',reason='runtime',runtime_code=exc.code,
                completed_operations=len(broker.calls)) from None
        return {'outcome':'expected_error','code':exc.code,'operations':len(broker.calls)}
    except Exception:
        raise SdkError('TEST',stage='replay_run',reason='runtime',completed_operations=len(broker.calls)) from None
    if 'error' in fixture:
        raise SdkError('TEST',stage='replay_compare',reason='expected_error',completed_operations=len(broker.calls))
    expected=copy.deepcopy(fixture.get('expected'))
    try:
        # Replay cannot freeze the host clock. This token is accepted only for
        # retrieved timestamps; run() requires that exact host-created value.
        # Source dates and every financial field still compare literally.
        for batch in expected['batches']:
            if batch.get('as_of')=='$acquired_at' and batch.get('timestamp_kind')=='retrieved':
                batch['as_of']=next(b['as_of'] for b in output.result['batches'] if b['scope']==batch['scope'])
        expected=Result.model_validate(expected).model_dump(mode='json')
    except Exception:
        raise SdkError('TEST',stage='replay_expected',reason='shape',completed_operations=len(broker.calls)) from None
    if len(broker.calls) != len(broker.transcript) or output.result != expected:
        reason='transcript' if len(broker.calls)!=len(broker.transcript) else 'result'
        raise SdkError('TEST',stage='replay_compare',reason=reason,completed_operations=len(broker.calls))
    return {'outcome':'passed','operations':len(broker.calls)}


def test_package(package):
    manifest,files = package.contents()
    results={}
    for index,name in enumerate(manifest.tests,1):
        try:
            fixture=read_json(files[name])
        except Exception:
            raise SdkError('TEST',stage='replay_fixture',reason='fixture',test_index=index,completed_operations=0) from None
        try:
            results[name]=replay(package,fixture)
        except SdkError as exc:
            raise exc.at_test(index) from None
    return results
