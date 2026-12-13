from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal

from .licaitong_web import SOURCE


class LoginBody(BaseModel):
    account_id: str | None = Field(default=None, max_length=100)
    account: str = Field(default='微信理财通', min_length=1, max_length=100)


class FlowBody(BaseModel):
    flow_id: str = Field(min_length=1, max_length=100)


class ConfirmBody(FlowBody):
    confirmed_account_and_values: Literal[True]
    save_session_locally: Literal[True]


def web_router(engine):
    router = APIRouter(prefix='/api/licaitong-web')
    service = engine.licaitong_web

    def idle():
        if any(s.startswith('licaitong') for s in engine.active) or any(
            engine.vault.get('adapter_connection', key, {}).get('account_id') in
            {a['id'] for a in service.accounts()} for key in engine.adapters.active):
            raise HTTPException(409, '请等待理财通同步结束后再修改网页登录。')

    @router.get('')
    def status():
        return service.status()

    @router.post('/start')
    def start(body: LoginBody):
        with engine.lock:
            engine.require_source(SOURCE)
            idle()
            return service.start(body.account_id, body.account)

    @router.post('/cancel')
    def cancel(body: FlowBody):
        service.cancel(body.flow_id)
        return service.status()

    @router.post('/confirm')
    def confirm(body: ConfirmBody):
        with engine.lock:
            engine.require_source(SOURCE)
            idle()
            return service.confirm(body.flow_id)

    @router.delete('')
    def disconnect():
        with engine.lock:
            idle()
            service.disconnect()
            return service.status()

    return router
