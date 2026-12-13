"""Connection-specific credential envelopes; guests receive only observations."""
from ..adapters.package import canonical, digest
from .errors import ConnectorError
from .http import HttpSpec
import secrets


def check_migration(account,namespace,values,connection=None):
    """Constrain the first stable bind using a host-owned legacy key recipe.

    A legacy key fingerprint is never a UID. Once the independently verified
    namespace is bound, normal UID checks govern subsequent credential rotation.
    An explicitly combined legacy family additionally requires each connection's
    original Key until that connection independently commits the same stable UID.
    """
    specific=(connection or {}).get('migration_credential_constraints',{}).get(namespace)
    if specific is None and (account.get('connector_identities',{}).get(namespace) or namespace=='account' and account.get('connector_identity')):return
    rules=specific if specific is not None else account.get('connector_credential_constraints',{}).get(namespace,[])
    for rule in rules:
        try:
            key=values[rule['field']]
            actual=digest((rule['prefix']+digest(key.encode('ascii'))).encode('ascii'))
            if not secrets.compare_digest(actual,rule['expected']):raise ValueError('Different legacy credential')
        except (KeyError,TypeError,ValueError,AttributeError,UnicodeError):raise ConnectorError('IDENTITY') from None


def prune_migration_secrets(vault):
    """Drop purpose-isolated legacy envelopes after their last task releases it."""
    with vault.transaction():
        references={c['migration_credential_ref'] for c in vault.all('connector_connection') if c.get('migration_credential_ref')}
        for row in vault.db.execute("SELECT id FROM records WHERE kind='secret' AND id LIKE 'connector-migration:%'").fetchall():
            if row[0] not in references:vault.delete('secret',row[0])


def uses(manifest, method):
    result = {}
    for name in manifest.methods[method].operations:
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
    return digest(canonical([manifest.id, package.publisher, connection['id'], connection['account_id'],
        connection['method'], uses(manifest, connection['method'])]))


def load(vault, package, manifest, connection):
    required = uses(manifest, connection['method'])
    if not required:
        return {}
    envelope = vault.get('secret', 'connector:'+connection['id'], {}).get('api', {})
    if (envelope.get('binding') != binding(package, manifest, connection) or
            set(envelope.get('values', {})) != set(required)):
        raise ConnectorError('CREDENTIALS')
    check_migration(vault.get('account',connection['account_id'],{}),manifest.methods[connection['method']].identity_namespace,envelope['values'],connection)
    return dict(envelope['values'])


def generation(vault,package,manifest,connection):
    if not load(vault,package,manifest,connection):raise ConnectorError('CREDENTIALS')
    stored=vault.get('secret','connector:'+connection['id'],{})
    envelope=stored.get('api',{})
    if not envelope.get('generation'):
        # Upgrade existing encrypted envelopes lazily. This random identity has
        # no derivation from credentials and is excluded from portable backup.
        envelope['generation']=secrets.token_hex(32);stored['api']=envelope
        vault.put('secret','connector:'+connection['id'],stored)
    return envelope['generation']


def validate_manifest(manifest):
    used = set()
    for method in manifest.methods:
        used.update(uses(manifest, method))
    if used != set(manifest.credentials):
        raise ConnectorError('OPERATION')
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
            if required - set(manifest.required_host_capabilities):
                raise ConnectorError('COMPATIBILITY')
