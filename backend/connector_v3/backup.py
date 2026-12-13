"""Portable metadata only; no package bytes, execution grants or credentials."""
import secrets
from typing import Annotated
from pydantic import Field
from ..models import Schedule
from .schema import Strict,Manifest,PackageId,Digest,Name


class Version(Strict):
    version: str
    digest: Digest
    publisher: Digest


class PackageRecord(Strict):
    id: PackageId
    manifest: Manifest
    active: Digest
    publisher: Digest
    versions: list[Version] = Field(min_length=1,max_length=200)


class ConnectionRecord(Strict):
    id: str = Field(min_length=1,max_length=100)
    adapter_id: PackageId
    account_id: str = Field(min_length=1,max_length=100)
    method: Name
    kind: str = Field(pattern='^(file|mail|api|browser|desktop)$')
    scopes: list[Name] = Field(min_length=1,max_length=10)
    partition_map: dict[Name,Name] = Field(default_factory=dict,max_length=10)
    config: dict = Field(max_length=20)
    schedule: Schedule
    pending_schedule: Schedule | None = None
    migration_source: str | None = Field(default=None,min_length=1,max_length=100)
    migration_account_id: str | None = Field(default=None,min_length=1,max_length=100)
    migration_credential_constraints: dict[Name,Annotated[list['CredentialConstraint'],Field(min_length=1,max_length=10)]] = Field(default_factory=dict,max_length=10)


class CredentialConstraint(Strict):
    field: Name
    prefix: str = Field(max_length=100)
    expected: Digest


def portable_record(kind,ident,value):
    if kind in ('connector_cost_basis','connector_cost_basis_history','connector_cost_report','connector_cost_report_history'):
        from .cost_pools import portable
        return portable(kind,ident,value)
    if kind in ('connector_baseline','connector_baseline_history'):
        from .baselines import portable
        return portable(kind,ident,value)
    model=PackageRecord if kind=='connector_package' else ConnectionRecord
    clean=model.model_validate({k:v for k,v in value.items() if k in model.model_fields}).model_dump(mode='json')
    if ident!=clean['id']:raise ValueError('Invalid connector ID')
    if kind=='connector_package':
        if clean['manifest']['id']!=ident or not any(v['digest']==clean['active'] and v['publisher']==clean['publisher'] for v in clean['versions']):
            raise ValueError('Invalid package history')
        clean.update(installed=False,enabled=False,permissions=None)
    else:
        from .schema import json_size
        json_size(clean['config'],64*1024)
        from .bundled import retired_method
        if retired_method(clean['adapter_id'],clean['method']):
            clean.pop('pending_schedule',None)
        else:
            clean['pending_schedule']=clean.get('pending_schedule') or clean['schedule']
        clean.update(schedule=Schedule().model_dump(),verified=False,grant=None)
        for field in ('migration_source','migration_account_id','migration_credential_constraints'):
            if not clean.get(field):clean.pop(field,None)
    clean['revision']=secrets.token_hex(16)
    return clean
