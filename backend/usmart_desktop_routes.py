from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal


class StartBody(BaseModel):
    account_id: str | None = Field(default=None, max_length=100)
    account: str = Field(default='盈立 SG', min_length=1, max_length=100)


class FlowBody(BaseModel):
    flow_id: str = Field(min_length=1, max_length=100)


class ConfirmBody(FlowBody):
    confirmed_account_and_scope: Literal[True]


def desktop_router(engine, *, cash=False):
    router = APIRouter(prefix='/api/usmart-desktop-cash' if cash else '/api/usmart-desktop')
    service = engine.usmart_desktop_cash if cash else engine.usmart_desktop

    def idle():
        if {'usmart_desktop', 'usmart_desktop_cash'} & engine.active:
            raise HTTPException(409, '请等待当前桌面同步结束。')

    @router.get('')
    def status():
        return service.status()

    @router.post('/start')
    def start(body: StartBody):
        with engine.lock:
            engine.require_source(service.source)
            idle()
            return service.start(body.account_id, body.account)

    @router.post('/confirm')
    def confirm(body: ConfirmBody):
        with engine.lock:
            engine.require_source(service.source)
            idle()
            return service.confirm(body.flow_id)

    @router.post('/cancel')
    def cancel(body: FlowBody):
        service.cancel(body.flow_id)
        return service.status()

    @router.delete('')
    def disconnect():
        with engine.lock:
            idle()
            service.disconnect()
            return service.status()

    return router
