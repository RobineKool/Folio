"""Data-only, signed archives. Never extract archives onto the filesystem."""
import base64
import hashlib
import io
import json
import stat
import zipfile
from pathlib import PurePosixPath
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from .schema import Manifest

MAX_PACKAGE = 16 * 1024 * 1024
MAX_EXPANDED = 32 * 1024 * 1024


class AdapterError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AdapterError('JSON 字段重复。')
        result[key] = value
    return result


def read_json(data):
    return json.loads(data, object_pairs_hook=unique_object, parse_constant=lambda _: (_ for _ in ()).throw(AdapterError('JSON 数字无效。')))


def read_signed_archive(data):
    """Verify the common archive envelope without interpreting a protocol version."""
    try:
        if not 0 < len(data) <= MAX_PACKAGE:
            raise AdapterError('适配包不得超过 16 MB。')
        files, total = {}, 0
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if not 3 <= len(archive.infolist()) <= 100:
                raise AdapterError('适配包文件数量异常。')
            for item in archive.infolist():
                path = PurePosixPath(item.filename)
                total += item.file_size
                if (item.filename in files or '\\' in item.filename or ':' in item.filename
                        or path.is_absolute() or '..' in path.parts or str(path) != item.filename
                        or item.is_dir() or stat.S_ISLNK(item.external_attr >> 16)
                        or item.flag_bits & 1 or total > MAX_EXPANDED):
                    raise AdapterError('适配包路径、大小或压缩格式不合法。')
                if item.file_size > MAX_PACKAGE:
                    raise AdapterError('适配包单个文件过大。')
                files[item.filename] = archive.read(item)
        signature = read_json(files.pop('signature.json'))
        hashes = {name: digest(content) for name, content in files.items()}
        if signature['files'] != hashes:
            raise AdapterError('适配包内容校验失败。')
        public = base64.b64decode(signature['public_key'], validate=True)
        Ed25519PublicKey.from_public_bytes(public).verify(
            base64.b64decode(signature['signature'], validate=True), canonical(hashes))
        return {'files': files, 'digest': digest(data), 'publisher': digest(public),
                'public_key': signature['public_key']}
    except AdapterError:
        raise
    except Exception:
        raise AdapterError('适配包结构、签名或兼容性校验失败。') from None


def inspect_package(data):
    try:
        archive = read_signed_archive(data)
        files = archive['files']
        manifest = Manifest.model_validate(read_json(files['manifest.json']))
        if manifest.parser.entry not in files or any(p not in files for p in manifest.tests):
            raise AdapterError('缺少解析器或测试样本。')
        if manifest.policy_file and manifest.policy_file not in files:
            raise AdapterError('缺少清单引用的签名策略文件。')
        return {**archive, 'manifest': manifest.model_dump()}
    except AdapterError:
        raise
    except Exception:
        raise AdapterError('适配包结构、签名或兼容性校验失败。') from None


def build_package(files, key):
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    hashes = {name: digest(value) for name, value in files.items()}
    signature = {'files': hashes, 'public_key': base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode(),
                 'signature': base64.b64encode(key.sign(canonical(hashes))).decode()}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted({**files, 'signature.json': canonical(signature)}.items()):
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content)
    return buffer.getvalue()


def permissions(manifest):
    result = []
    for item in manifest['access']:
        data = item['data']
        parser_input = data in ('document_text', 'api_response')
        result.append({**item, 'reader': 'parser' if parser_input else 'host',
                       'required': data != 'pdf_password', 'persisted': not parser_input,
                       'retention': '仅处理期间；保存规范化持仓与来源摘要' if parser_input else '连接凭证在本机加密保存；单次文件密码用后释放',
                       'recipient': '仅本机' if data in ('document_text', 'pdf_password', 'api_response') else '已连接邮箱服务' if data == 'mail_credentials' else '已核验券商接口'})
    return result
