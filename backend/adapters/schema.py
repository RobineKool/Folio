from pydantic import BaseModel, ConfigDict


APP_VERSION = '0.6.0'


def version(value):
    import re
    if not re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', value):
        raise ValueError('版本必须为主版本.次版本.修订版本。')
    return tuple(map(int, value.split('.')))


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')
