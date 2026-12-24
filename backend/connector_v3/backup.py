"""Portable metadata only; no package bytes, execution grants or credentials."""
import secrets
from pydantic import Field
from ..models import Schedule
from .schema import Strict,WireManifest,PackageId,Digest,Name


class Version(Strict):
    version: str
    digest: Digest
    publisher: Digest


class PackageRecord(Strict):
    id: PackageId
    manifest: WireManifest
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
    partition_map: dict[Name,Name] = Field(min_length=1,max_length=10)
    config: dict = Field(max_length=20)
    schedule: Schedule
    pending_schedule: Schedule | None = None


def portable_record(kind,ident,value):
    if not isinstance(value, dict):
        raise ValueError('Invalid connector record')
    if kind in ('connector_cost_basis','connector_cost_basis_history','connector_cost_report','connector_cost_report_history'):
        from .cost_pools import portable
        return portable(kind,ident,value)
    if kind in ('connector_baseline','connector_baseline_history'):
        from .baselines import portable
        return portable(kind,ident,value)
    model=PackageRecord if kind=='connector_package' else ConnectionRecord
    clean=model.model_validate({k:v for k,v in value.items() if k in model.model_fields}).model_dump(mode='json')
    if kind=='connector_connection' and (len(set(clean['scopes']))!=len(clean['scopes']) or
            set(clean['scopes'])!=set(clean['partition_map']) or
            len(set(clean['partition_map'].values()))!=len(clean['scopes'])):
        raise ValueError('Invalid partition map')
    if ident!=clean['id']:raise ValueError('Invalid connector ID')
    if kind=='connector_package':
        if clean['manifest']['id']!=ident or not any(v['digest']==clean['active'] and v['publisher']==clean['publisher'] for v in clean['versions']):
            raise ValueError('Invalid package history')
        # Portable backups carry inert historical metadata only (no package bytes,
        # credentials or execution grants). Retired versions remain backupable and
        # restorable so historical assets stay owned by the user, while execution,
        # install, enable and rollback still enforce check_release().
        from ..adapters.trust import check_publisher
        check_publisher(ident, clean['publisher'])
        clean.update(installed=False,enabled=False,permissions=None)
    else:
        from .schema import json_size
        json_size(clean['config'],64*1024)
        clean['pending_schedule']=clean.get('pending_schedule') or clean['schedule']
        clean.update(schedule=Schedule().model_dump(),verified=False,grant=None)
    clean['revision']=secrets.token_hex(16)
    return clean
