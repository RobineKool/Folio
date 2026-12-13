"""Bounded choices for a read-only migration preflight, never a run grant."""
from pydantic import Field,field_validator

from .schema import Strict
from .errors import ConnectorError


class ResolveBody(Strict):
    preview_id: str = Field(min_length=1,max_length=200)
    choices: dict[str,str] = Field(max_length=1000)

    @field_validator('choices')
    @classmethod
    def bounded(cls,value):
        if any(not 1<=len(key)<=100 or not 1<=len(item)<=100 for key,item in value.items()):
            raise ValueError('Invalid migration choice')
        return value


def validate_choices(choices):
    if choices is None:choices={}
    if (type(choices) is not dict or len(choices)>1000 or
            any(type(key) is not str or type(value) is not str or not 1<=len(key)<=100 or not 1<=len(value)<=100
                for key,value in choices.items())):
        raise ConnectorError('INPUT')
    return dict(choices)


def resolve(issues,choices):
    choices=validate_choices(choices)
    offered={issue['id']:{option['id'] for option in issue['options']} for issue in issues}
    if any(key not in offered or value not in offered[key] for key,value in choices.items()):raise ConnectorError('INPUT')
    for issue in issues:issue['selected']=choices.get(issue['id'])
    return dict(choices),all(issue['selected'] is not None for issue in issues)
