"""Connection-specific credential envelopes; guests receive only observations."""
from ..adapters.package import canonical, digest
from .errors import ConnectorError
from .http import HttpSpec


def uses(manifest, method, scopes=None):
    from .authorization import method_operations
    result = {}
    if method not in manifest.methods:raise ConnectorError('AUTHORIZATION')
    if scopes is not None and (not scopes or set(scopes) - set(manifest.methods[method].scopes)):
        raise ConnectorError('AUTHORIZATION')
    selected = method_operations(manifest, method, scopes) if scopes is not None else manifest.methods[method].operations
    for name in selected:
        operation = manifest.operations[name]
        if operation.capability != 'http.request':
            continue
        spec = HttpSpec.model_validate(operation.spec)
        for field in (spec.auth.key, spec.auth.secret):
            if field:
                result.setdefault(field, []).append({
                    'origin': spec.origin, 'path': spec.path, 'method': spec.method,
                    'encoding': spec.encoding, 'auth': spec.auth.model_dump(mode='json'),
                    'constants':spec.constants, 'parameters':spec.parameters, 'headers':spec.headers,
                    'argument_schema':{k:v.model_dump(mode='json') for k,v in operation.parameters.items()}})
    return result


def binding(package, manifest, connection):
    # Pin the entire credential usage contract across package replacements.
    # A narrower grant may only load the fields its selected operations use.
    return digest(canonical([manifest.id, package.publisher, connection['id'], connection['account_id'],
        connection['method'], uses(manifest, connection['method'])]))


def load(vault, package, manifest, connection):
    required = uses(manifest, connection['method'], connection['scopes'])
    if not required:
        return {}
    envelope = vault.get('secret', 'connector:'+connection['id'], {}).get('api', {})
    if (not envelope.get('generation') or envelope.get('binding') != binding(package, manifest, connection) or
            set(envelope.get('values', {})) != set(required)):
        raise ConnectorError('CREDENTIALS')
    return dict(envelope['values'])


def generation(vault,package,manifest,connection):
    if not load(vault,package,manifest,connection):raise ConnectorError('CREDENTIALS')
    stored=vault.get('secret','connector:'+connection['id'],{})
    envelope=stored.get('api',{})
    if not envelope.get('generation'):raise ConnectorError('CREDENTIALS')
    return envelope['generation']


CAPABILITY_MIN_APP = {
    'http.response_errors.v1': '0.6.1',
}

RESPONSE_ERROR_MIN_APP = {
    'API_COMPLIANCE': '0.6.2',
}


def validate_manifest(manifest):
    from ..adapters.schema import version as parse_version
    used = set()
    for method in manifest.methods:
        used.update(uses(manifest, method))
    if used != set(manifest.credentials):
        raise ConnectorError('OPERATION')
    min_required = None
    for capability in manifest.required_host_capabilities:
        needed = CAPABILITY_MIN_APP.get(capability)
        if needed and (min_required is None or parse_version(needed) > parse_version(min_required)):
            min_required = needed
    for operation in manifest.operations.values():
        if operation.capability.startswith('checkpoint.') and 'checkpoint.v1' not in manifest.required_host_capabilities:
            raise ConnectorError('COMPATIBILITY')
        if operation.capability == 'http.request':
            spec = HttpSpec.model_validate(operation.spec)
            required = {'http.v1'}
            if spec.auth.kind != 'none':
                required.add('auth.'+spec.auth.kind+'.v1')
            if spec.auth.clock_recovery:required.add('auth.clock.v1')
            if spec.auth.external_clock:required.add('auth.external_clock.v1')
            if spec.requires_structure():required.add('http.structure.v1')
            if spec.response_errors:
                required.add('http.response_errors.v1')
                for rule in spec.response_errors:
                    needed = RESPONSE_ERROR_MIN_APP.get(rule.reason)
                    if needed and (min_required is None or parse_version(needed) > parse_version(min_required)):
                        min_required = needed
            if required - set(manifest.required_host_capabilities):
                raise ConnectorError('COMPATIBILITY')
    if min_required and parse_version(manifest.min_app) < parse_version(min_required):
        raise ConnectorError('COMPATIBILITY')
