"""Encrypted cursor hints scoped to one authorization generation, never evidence."""
import time
from pydantic import Field

from ..adapters.package import canonical,digest
from .broker import Observation
from .errors import ConnectorError
from .schema import Name,Strict,configured,json_size

KIND='connector_checkpoint'


class CheckpointSpec(Strict):
    slot: Name
    ttl_seconds: int = Field(default=86400,ge=60,le=7*86400)


def clear(vault,connection):
    for value in vault.all(KIND):
        if value['connection_id']==connection:vault.delete(KIND,value['id'])


class CheckpointBroker:
    capabilities=frozenset({'checkpoint.read','checkpoint.write','checkpoint.delete','checkpoint.v1'})
    simulation=False

    def __init__(self,vault,session=None):
        self.vault=vault;self.session=session;self.closed=False

    def validate(self,operation):
        try:
            CheckpointSpec.model_validate(operation.spec)
            expected={'value'} if operation.capability=='checkpoint.write' else set()
            if operation.capability not in self.capabilities-{'checkpoint.v1'} or set(operation.parameters)!=expected:
                raise ValueError('Invalid checkpoint operation')
            if expected:
                field=operation.parameters['value']
                if field.type!='string' or not field.required or field.max_length>2000:raise ValueError('Invalid cursor')
        except Exception:raise ConnectorError('OPERATION') from None

    def execute(self,operation,arguments,*,deadline,cancel):
        self.validate(operation)
        if self.closed or not self.session:raise ConnectorError('AUTHORIZATION')
        if cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        try:arguments=configured(operation.parameters,arguments)
        except Exception:raise ConnectorError('OPERATION') from None
        spec=CheckpointSpec.model_validate(operation.spec)
        c=self.session['connection'];ident=digest(canonical([c['id'],spec.slot]))
        generation=self.session['generation']
        with self.vault.transaction():
            current=self.vault.get('connector_connection',c['id'])
            package=self.vault.get('connector_package',c['adapter_id'],{})
            if (not current or current['revision']!=c['revision'] or not package.get('enabled')
                    or package.get('active')!=self.session['package_digest']):raise ConnectorError('CONFLICT')
            value=self.vault.get(KIND,ident)
            if value and (value['generation']!=generation or value['expires']<=time.time()):
                self.vault.delete(KIND,ident);value=None
            if operation.capability=='checkpoint.read':
                return Observation({'value':value['value'] if value else None})
            if operation.capability=='checkpoint.delete':
                self.vault.delete(KIND,ident)
            else:
                json_size(arguments['value'],8*1024)
                entries=[v for v in self.vault.all(KIND) if v['connection_id']==c['id']]
                if not value and len(entries)>=20:raise ConnectorError('LIMIT')
                self.vault.put(KIND,ident,{'id':ident,'connection_id':c['id'],'adapter_id':c['adapter_id'],
                    'generation':generation,'expires':int(time.time())+spec.ttl_seconds,'value':arguments['value']})
        return Observation({'saved':True})

    def close(self):
        self.session=None;self.closed=True


def session(package,manifest,connection,account):
    from .package import permission_digest
    return {'connection':connection,'package_digest':package.digest,
        'generation':digest(canonical([package.digest,package.publisher,permission_digest(manifest),
            connection['revision'],connection['account_id'],connection['method'],connection['scopes'],
            connection['config'],account.get('connector_identities',{}),account.get('fingerprint')]))}
