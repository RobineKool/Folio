"""User taxonomy, stored separately from imported positions and financial costs."""
import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Color = Literal['sage', 'blue', 'amber', 'rose', 'violet', 'slate']


class TagError(ValueError):
    pass


class TagConflict(TagError):
    pass


class Named(BaseModel):
    name: str = Field(min_length=1, max_length=40)

    @field_validator('name')
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value or any(ord(c) < 32 for c in value):
            raise ValueError('请输入有效名称。')
        return value


class Tag(Named):
    id: str = Field(pattern=r'^[a-f0-9]{32}$')


class Group(Named):
    id: str = Field(pattern=r'^[a-f0-9]{32}$')
    color: Color = 'sage'
    tags: list[Tag] = Field(default_factory=list, max_length=100)


class Catalog(BaseModel):
    version: str = Field(default='initial', min_length=1, max_length=64)
    groups: list[Group] = Field(default_factory=list, max_length=100)
    assignments: dict[str, list[str]] = Field(default_factory=dict)

    @model_validator(mode='after')
    def consistent(self):
        names, ids, tag_ids = set(), set(), set()
        for group in self.groups:
            if group.name.casefold() in names or group.id in ids:
                raise ValueError('分类名称或标识重复。')
            names.add(group.name.casefold()); ids.add(group.id)
            local_names = set()
            for tag in group.tags:
                if tag.name.casefold() in local_names or tag.id in ids:
                    raise ValueError('同一分类下标签名称或标识重复。')
                local_names.add(tag.name.casefold()); ids.add(tag.id); tag_ids.add(tag.id)
        if len(self.assignments) > 10000:
            raise ValueError('标的标签记录过多。')
        for instrument, assigned in self.assignments.items():
            if not instrument or len(instrument) > 200 or len(assigned) > 32 or len(set(assigned)) != len(assigned) or not set(assigned) <= tag_ids:
                raise ValueError('标的标签记录无效。')
        return self


class TagChange(BaseModel):
    version: str = Field(min_length=1, max_length=64)
    action: Literal['create_group', 'update_group', 'delete_group', 'create_tag', 'update_tag', 'delete_tag']
    group_id: str | None = Field(default=None, max_length=32)
    tag_id: str | None = Field(default=None, max_length=32)
    name: str | None = Field(default=None, max_length=40)
    color: Color | None = None


class AssignmentBody(BaseModel):
    version: str = Field(min_length=1, max_length=64)
    tag_ids: list[str] = Field(max_length=32)


def read_catalog(vault):
    return Catalog.model_validate(vault.get('tag_catalog', 'main', {})).model_dump()


def public_catalog(catalog):
    usage = {}
    for ids in catalog['assignments'].values():
        for ident in ids:
            usage[ident] = usage.get(ident, 0) + 1
    return {k: catalog[k] for k in ('version', 'groups')} | {'usage': usage}


def tag_index(catalog):
    return {t['id']: {**t, 'group_id': g['id'], 'group_name': g['name'], 'color': g['color']}
            for g in catalog['groups'] for t in g['tags']}


def check_version(catalog, expected):
    if catalog['version'] != expected:
        raise TagConflict('分类或标签已更新，请重新打开面板后再保存。')


def persist(vault, catalog):
    catalog['version'] = uuid.uuid4().hex
    try:
        catalog = Catalog.model_validate(catalog).model_dump()
    except ValueError:
        raise TagError('名称不能重复或留空；最多 100 个分类、每类 100 个标签、每个标的 32 个标签。') from None
    vault.put('tag_catalog', 'main', catalog)
    return public_catalog(catalog)


def change_catalog(vault, body):
    with vault.lock:
        data = read_catalog(vault)
        check_version(data, body.version)
        if body.action == 'create_group':
            data['groups'].append({'id': uuid.uuid4().hex, 'name': body.name, 'color': body.color or 'sage', 'tags': []})
        else:
            group = next((g for g in data['groups'] if g['id'] == body.group_id), None)
            if not group:
                raise TagConflict('分类不存在，请刷新面板。')
            removed = set()
            if body.action == 'update_group':
                group.update(name=body.name, color=body.color or group['color'])
            elif body.action == 'delete_group':
                removed = {t['id'] for t in group['tags']}
                data['groups'].remove(group)
            elif body.action == 'create_tag':
                group['tags'].append({'id': uuid.uuid4().hex, 'name': body.name})
            else:
                tag = next((t for t in group['tags'] if t['id'] == body.tag_id), None)
                if not tag:
                    raise TagConflict('标签不存在，请刷新面板。')
                if body.action == 'update_tag':
                    tag['name'] = body.name
                else:
                    removed.add(tag['id']); group['tags'].remove(tag)
            if removed:
                data['assignments'] = {key: [t for t in ids if t not in removed] for key, ids in data['assignments'].items()}
                data['assignments'] = {key: ids for key, ids in data['assignments'].items() if ids}
        return persist(vault, data)


def assign_tags(vault, holding_id, body):
    from .portfolio import dashboard
    with vault.lock:
        data = read_catalog(vault)
        check_version(data, body.version)
        row = next((h for h in dashboard(vault)['holdings'] if h['id'] == holding_id), None)
        if not row or row['excluded'] or row['symbol'].startswith('ROUNDING.'):
            raise TagConflict('持仓已变化或是对账记录，请在当前标的上设置标签。')
        if not set(body.tag_ids) <= tag_index(data).keys() or len(set(body.tag_ids)) != len(body.tag_ids):
            raise TagConflict('所选标签已不存在或重复，请重新选择。')
        if body.tag_ids:
            data['assignments'][row['instrument_id']] = body.tag_ids
        else:
            data['assignments'].pop(row['instrument_id'], None)
        return persist(vault, data)
