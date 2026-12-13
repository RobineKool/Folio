"""Bound request bodies and keep multipart uploads out of OS temporary files."""

import asyncio
import io
import threading

from fastapi import HTTPException, Request
from fastapi.routing import APIRoute
from starlette.datastructures import Headers, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.responses import JSONResponse
from python_multipart.multipart import parse_options_header

MIB = 1024 * 1024
DEFAULT_BODY_LIMIT = 14 * MIB
DEFAULT_FILE_LIMIT = 12 * MIB
FORM_OVERHEAD = 64 * 1024
MAX_FIELD_SIZE = 16 * 1024
MAX_FIELDS = 16
MAX_ACTIVE_UPLOADS = 2
UPLOAD_TIMEOUT = 30
FILE_LIMITS = {
    '/api/import/csv': 2 * MIB,
    '/api/import/usmart': DEFAULT_FILE_LIMIT,
    '/api/import/licaitong': DEFAULT_FILE_LIMIT,
    '/api/backup/restore': DEFAULT_FILE_LIMIT,
    '/api/imports/preview': DEFAULT_FILE_LIMIT,
    '/api/adapters/inspect': 16 * MIB,
    '/api/adapters/policies/inspect': 256 * 1024,
}


class RequestBodyLimit:
    """Count actual ASGI bytes, including chunked bodies, after local authentication."""

    def __init__(self, app):
        self.app = app
        self._active = 0
        self._lock = threading.Lock()

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        file_limit = FILE_LIMITS.get(scope['path'])
        limit = file_limit + FORM_OVERHEAD if file_limit is not None else DEFAULT_BODY_LIMIT
        lengths = headers.getlist('content-length')
        declared = None
        if lengths:
            raw = lengths[0]
            if (len(lengths) != 1 or not raw.isascii() or not raw.isdecimal()
                    or len(raw) > 20 or 'transfer-encoding' in headers):
                return await JSONResponse({'detail': '请求长度格式无效。'}, 400)(scope, receive, send)
            declared = int(raw)
            if declared > limit:
                return await JSONResponse({'detail': '上传内容超过大小限制。'}, 413)(scope, receive, send)

        multipart = headers.get('content-type', '').split(';', 1)[0].strip().lower() == 'multipart/form-data'
        if multipart:
            with self._lock:
                busy = self._active >= MAX_ACTIVE_UPLOADS
                if not busy:
                    self._active += 1
            if busy:
                return await JSONResponse({'detail': '已有文件正在处理，请稍后重试。'}, 429)(scope, receive, send)
        total = 0
        deadline = asyncio.get_running_loop().time() + UPLOAD_TIMEOUT

        async def bounded_receive():
            nonlocal total
            if multipart:
                try:
                    message = await asyncio.wait_for(receive(), max(0, deadline - asyncio.get_running_loop().time()))
                except TimeoutError:
                    raise HTTPException(408, '上传超时，请重试。') from None
            else:
                message = await receive()
            if message['type'] == 'http.request':
                total += len(message.get('body', b''))
                if total > limit:
                    raise HTTPException(413, '上传内容超过大小限制。')
                if declared is not None and (total > declared or (not message.get('more_body', False) and total != declared)):
                    raise HTTPException(400, '请求长度与内容不一致。')
            return message

        try:
            await self.app(scope, bounded_receive, send)
        finally:
            if multipart:
                with self._lock:
                    self._active -= 1


class _MemoryFile(io.BytesIO):
    # Starlette UploadFile uses this attribute to identify in-memory files.
    # BytesIO cannot roll over to disk, even if a consumer asks for fileno().
    _rolled = False


def _decode(value, charset):
    try:
        return value.decode(charset)
    except (LookupError, UnicodeDecodeError):
        return value.decode('utf-8', errors='replace')


class MemoryMultipartParser(MultiPartParser):
    """Use per-request memory files; never change Starlette's global parser."""

    def __init__(self, headers, stream, *, file_limit, max_files=1, max_fields=MAX_FIELDS,
                 max_part_size=MAX_FIELD_SIZE):
        super().__init__(headers, stream, max_files=max_files, max_fields=max_fields, max_part_size=max_part_size)
        self.file_limit = file_limit
        self._file_bytes = 0
        self._complete = False

    def on_headers_finished(self):
        _, options = parse_options_header(self._current_part.content_disposition)
        if b'name' not in options:
            raise MultiPartException('上传字段缺少名称。')
        self._current_part.field_name = _decode(options[b'name'], self._charset)
        if b'filename' not in options:
            self._current_fields += 1
            if self._current_fields > self.max_fields:
                raise HTTPException(413, '上传字段过多。')
            return
        self._current_files += 1
        if self._current_files > self.max_files:
            raise HTTPException(413, '每次只能上传一个文件。')
        memory = _MemoryFile()
        self._files_to_close_on_error.append(memory)
        self._current_part.file = UploadFile(
            file=memory, size=0, filename=_decode(options[b'filename'], self._charset),
            headers=Headers(raw=self._current_part.item_headers),
        )
        self._file_bytes = 0

    def on_part_data(self, data, start, end):
        if self._current_part.file is not None:
            self._file_bytes += end - start
            if self._file_bytes > self.file_limit:
                raise HTTPException(413, '文件超过此导入方式的大小限制。')
        elif len(self._current_part.data) + end - start > self.max_part_size:
            raise HTTPException(413, '上传字段过大。')
        super().on_part_data(data, start, end)

    def on_end(self):
        self._complete = True

    async def parse(self):
        try:
            result = await super().parse()
            if not self._complete:
                raise MultiPartException('上传内容不完整，请重新选择文件。')
            return result
        except BaseException:
            for file in self._files_to_close_on_error:
                file.close()
            raise


class MemoryUploadRequest(Request):
    async def _get_form(self, *, max_files=1000, max_fields=1000, max_part_size=MIB):
        content_type = self.headers.get('content-type', '').split(';', 1)[0].strip().lower()
        if content_type != 'multipart/form-data':
            return await super()._get_form(max_files=max_files, max_fields=min(max_fields, MAX_FIELDS),
                                           max_part_size=min(max_part_size, MAX_FIELD_SIZE))
        if self._form is None:
            parser = MemoryMultipartParser(
                self.headers, self.stream(), file_limit=FILE_LIMITS.get(self.scope['path'], DEFAULT_FILE_LIMIT),
                max_files=min(max_files, 1), max_fields=min(max_fields, MAX_FIELDS),
                max_part_size=min(max_part_size, MAX_FIELD_SIZE),
            )
            try:
                self._form = await parser.parse()
            except MultiPartException:
                raise HTTPException(400, '上传表单无效或不完整。') from None
        return self._form


class MemoryUploadRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def memory_upload(request):
            return await handler(MemoryUploadRequest(request.scope, request.receive))

        return memory_upload
