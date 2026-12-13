"""Shared bounded JSON lookup, independent of any parser or runner."""
from .package import AdapterError


def path_value(value, path):
    if not isinstance(path, str) or len(path) > 200:
        raise AdapterError('字段路径无效。')
    for part in path.split('.') if path else []:
        if isinstance(value, list) and part.isdecimal():
            value = value[int(part)]
        else:
            value = value[part]
    return value
