"""Cancellable host work in bounded processes; only fixed, trusted jobs are allowed."""
import multiprocessing
import time

from ..adapters.package import canonical, read_json
from .errors import ConnectorError

MAX_REPLY = 16 * 1024 * 1024


def _worker(pipe, kind, payload):
    try:
        from ..adapters.limits import process_memory_limit
        job = process_memory_limit()
        import logging
        logging.disable(logging.CRITICAL)
        if kind == 'extract':
            from .files import extract
            result = extract(**payload)
        elif kind == 'mail':
            from .mailbox import collect
            result = collect(**payload)
        elif kind in ('text_evidence','paged_evidence'):
            if kind=='text_evidence':from .text_evidence import reconstruct
            else:from .paged_evidence import reconstruct
            identity,batch=reconstruct(**payload)
            result={'identity':identity.model_dump(mode='json'),'batch':batch.model_dump(mode='json')}
        elif kind == 'http':
            from .http import acquire
            result = acquire(**payload)
        elif kind == 'browser_evidence':
            from .browser_evidence import reconstruct
            from .schema import Manifest
            import threading
            manifest=Manifest.model_validate(payload.pop('manifest'))
            method=manifest.methods[payload.pop('method')]
            result=reconstruct(manifest=manifest,method=method,**payload,
                deadline=time.monotonic()+30,cancel=threading.Event()).model_dump(mode='json')
        else:
            raise ConnectorError('OPERATION')
        raw = canonical({'result':result})
        if len(raw)>MAX_REPLY:
            raise ConnectorError('LIMIT')
        pipe.send_bytes(raw)
    except ConnectorError as exc:
        pipe.send_bytes(canonical({'error':exc.code,**({'http_reason':exc.http_reason} if exc.http_reason else {})}))
    except BaseException:
        pipe.send_bytes(canonical({'error':'INPUT'}))
    finally:
        pipe.close()


def execute(kind,payload,*,deadline,cancel):
    if kind not in ('extract','mail','text_evidence','paged_evidence','http','browser_evidence'):
        raise ConnectorError('OPERATION')
    ctx=multiprocessing.get_context('spawn')
    parent,child=ctx.Pipe(duplex=False)
    process=ctx.Process(target=_worker,args=(child,kind,payload),daemon=True)
    try:
        if cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        process.start();child.close()
        while True:
            if cancel.is_set():raise ConnectorError('CANCELLED')
            remaining=deadline-time.monotonic()
            if remaining<=0:raise ConnectorError('TIMEOUT')
            if parent.poll(min(.05,remaining)):
                message=read_json(parent.recv_bytes(MAX_REPLY))
                if cancel.is_set():raise ConnectorError('CANCELLED')
                if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
                if 'error' in message:raise ConnectorError(message['error'],http_reason=message.get('http_reason',''))
                return message['result']
    except ConnectorError:
        raise
    except Exception:
        raise ConnectorError('INPUT') from None
    finally:
        parent.close();child.close()
        if process.pid is not None:
            if process.is_alive():process.terminate()
            process.join(3)
            if process.is_alive():process.kill();process.join(3)
            process.close()
