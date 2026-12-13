"""Read-only legacy archive/manifest inspection, independent of runtime support.

Returned archives contain no parser files or execution authority. Signature,
entry/reference structure and all declaration checks remain enforced.
"""
from .package import AdapterError, read_json, read_signed_archive
from .schema import Manifest


def manifest(value):
    return Manifest.model_validate(value, context={'purpose': 'historical_metadata'}).model_dump()


def archive(data):
    try:
        checked = read_signed_archive(data)
        files = checked['files']
        value = manifest(read_json(files['manifest.json']))
        if value['parser']['entry'] not in files or any(path not in files for path in value['tests']):
            raise AdapterError('历史适配包缺少解析器或样本引用。')
        if value.get('policy_file') and value['policy_file'] not in files:
            raise AdapterError('历史适配包缺少策略引用。')
        return {'raw': bytes(data), 'manifest': value, 'digest': checked['digest'], 'publisher': checked['publisher']}
    except AdapterError:
        raise
    except Exception:
        raise AdapterError('历史适配包结构或签名校验失败。') from None
