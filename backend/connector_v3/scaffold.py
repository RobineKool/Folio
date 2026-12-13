"""Create an isolated source project; never execute compilers or generate keys."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from ..adapters.package import canonical, read_json
from .schema import Manifest
from .sdk_errors import SdkError


TEMPLATES = ('statement', 'paged', 'api', 'browser', 'desktop')
ROOT = Path(__file__).resolve().parent
PUBLISH_DELAYS = (.05, .1, .2, .4, .8)


def _target_exists(target):
    return target.exists() or target.is_symlink() or (hasattr(target,'is_junction') and target.is_junction())


def _publish_project(project, target):
    for attempt in range(len(PUBLISH_DELAYS) + 1):
        if _target_exists(target):
            raise SdkError('PACKAGE',stage='project_target',reason='target_exists',created=False,
                publish_attempts=attempt or None)
        try:
            project.rename(target)
            return
        except OSError as exc:
            if _target_exists(target):
                raise SdkError('PACKAGE',stage='project_target',reason='target_exists',created=False,
                    publish_attempts=attempt+1) from None
            # Observed Windows access denial at the final atomic rename. Some
            # transient file handles deny directory renames; permanent denial
            # still fails after this small bound. Never retry unrelated errors.
            if getattr(exc,'winerror',None) in (5,32,33) and attempt < len(PUBLISH_DELAYS):
                time.sleep(PUBLISH_DELAYS[attempt])
                continue
            raise SdkError('INPUT',stage='project_publish',reason='io',errno=exc.errno,
                winerror=getattr(exc,'winerror',None),created=False,publish_attempts=attempt+1) from None


def create_project(directory, *, template, package_id, name, author):
    stage = 'project_manifest'; created = False
    try:
        if template not in TEMPLATES or not isinstance(package_id,str) or package_id.startswith('org.folio.'):
            raise SdkError('PACKAGE',stage=stage,reason='input',created=False)
        source = ROOT / 'examples' / template
        manifest = read_json((source / 'manifest.json').read_bytes())
        manifest.update(id=package_id, name=name, author=author, version='0.1.0')
        manifest = Manifest.model_validate(manifest)
        # Read every asset before creating anything. Never copy target/, keys,
        # prebuilt Wasm or arbitrary example files.
        stage = 'project_assets'
        files = {'manifest.json': canonical(manifest.model_dump(mode='json')),
                 'connector.rs': (source / 'connector.rs').read_bytes(),
                 'Cargo.lock': (source / 'Cargo.lock').read_bytes(),
                 'Cargo.toml': (source / 'Cargo.toml').read_bytes().replace(b'../../sdk', b'.folio-sdk'),
                 '.folio-sdk/Cargo.toml': (ROOT / 'sdk/Cargo.toml').read_bytes(),
                 '.folio-sdk/lib.rs': (ROOT / 'sdk/lib.rs').read_bytes(),
                 'LICENSE': (ROOT.parents[1] / 'LICENSE').read_bytes(),
                 '.gitignore': b'/target/\n/connector.wasm\n*.folio-adapter\n*.key\n',
                 'README.md': _instructions(template).encode('utf-8')}
        for test in manifest.tests:
            files[test] = (source / test).read_bytes()
        if template == 'browser':
            files['source.html'] = (source / 'source.html').read_bytes()
        stage = 'project_target'
        requested = Path(directory).absolute()
        target = requested.parent.resolve(strict=True) / requested.name
        if _target_exists(target):
            raise SdkError('PACKAGE',stage=stage,reason='target_exists',created=False)
        stage = 'project_stage'
        # Only this invocation's staging directory is cleaned on failure.
        with TemporaryDirectory(prefix='.folio-project-', dir=target.parent) as staging:
            project = Path(staging) / 'project'
            project.mkdir()
            stage = 'project_write'
            for relative, data in files.items():
                path = project / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            stage = 'project_publish'
            _publish_project(project, target)
            created = True
            stage = 'project_cleanup'
    except SdkError:
        raise
    except OSError as exc:
        raise SdkError('INPUT',stage=stage,reason='io',errno=exc.errno,
            winerror=getattr(exc,'winerror',None),created=created) from None
    except (ValueError,TypeError):
        raise SdkError('INPUT',stage=stage,reason='input',created=created) from None
    return {'id': manifest.id, 'template': template, 'development_only': True}


def _instructions(template):
    guidance = {
        'statement': 'The JSON statement template supports file and mail with independent statement proof.',
        'paged': 'The paged template teaches bounded traversal with simulated responses; it does not declare a live HTTP proof.',
        'api': 'The API template uses host-injected header authentication, two complete bounded page scans and stable identity checks. Replace the synthetic origin, field rules and fixtures together; never put keys in configuration or Wasm.',
        'browser': 'The browser template declares fixed DOM fields for the synthetic source.html contract, a stable account ID and two settled reads with exact totals. The source page is teaching material and is not included in signed packages. Replace selectors, source rules and fixtures together.',
        'desktop': 'The desktop template only reads a fixed synthetic UIA window and an eight-digit account ID. Available plus frozen cash must equal net assets minus positions in two readings. Start the independent test program yourself; this package cannot launch software or navigate controls.'
    }[template]
    return f'''# Independent connector project

Template: `{template}`. All accounts, values and responses are synthetic.
This project contains source, a local Rust SDK, locked dependencies and offline
fixtures. It contains no Wasm binary, signing key, host modules or personal data.
{guidance}

From this project directory, with Rust and the wasm32 target installed:

```powershell
cargo build --locked --target wasm32-unknown-unknown --release
Copy-Item -LiteralPath target/wasm32-unknown-unknown/release/folio_connector_example.wasm -Destination connector.wasm
```

Edit `connector.rs`, the manifest and synthetic fixtures together. Monetary
values remain decimal strings; unknown quantities and costs remain unknown.
The browser/desktop teaching sources display nonnegative canonical amounts
with exactly two decimal places and at most 32 characters. Unexpected formats
are rejected. Adapt the signed field rules, parser and fixtures for your source.
Guest failure codes are IDENTITY, INCOMPLETE, LOGIN_REQUIRED, SOURCE_CHANGED
and START_PAGE. Cancellation, resource limits and native driver errors are
controlled by the host; do not invent extra guest error codes or endless retries.
Keep LICENSE with the copied SDK. Cargo may need its dependency registry;
use `--offline` only when those locked dependencies are already cached.

Run the protocol 3 CLI from the host source checkout, passing this project's
absolute directory as PROJECT. Choose KEY outside PROJECT and a new OUTPUT:

```text
python -m backend.connector_v3.cli keygen KEY
python -m backend.connector_v3.cli pack PROJECT --key KEY --output OUTPUT.folio-adapter
python -m backend.connector_v3.cli validate OUTPUT.folio-adapter
python -m backend.connector_v3.cli test OUTPUT.folio-adapter
```

The key belongs to you. Never commit it or include it in the package. `pack`
validates the signed package and replays its fixtures before writing output.
Offline replay uses a simulator and cannot write portfolio records. Passing it
does not prove source authenticity or replace independent acquisition checks.
Live development uses a separate empty data directory and explicit permissions.
'''
