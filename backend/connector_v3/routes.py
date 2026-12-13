"""Uniform connection/run/preview endpoints for every protocol 3 package."""
import asyncio
from fastapi import APIRouter,File,Form,UploadFile
from pydantic import Field

from ..models import Schedule
from ..uploads import MemoryUploadRoute
from .errors import ConnectorError
from .schema import Strict
from .service import ConnectionBody
from .baselines import BaselineBody,BaselineClear
from .cost_pools import Confirm as CostConfirm


class CommitBody(Strict):
    preview_id: str
    approve_quotes: bool = False
    save_browser_session: bool = False


class ScheduleBody(Strict):
    schedule: Schedule
    revision: str


class CredentialBody(Strict):
    pdf_password: str | None = Field(default=None,max_length=200)
    api: dict[str,str] | None = Field(default=None,max_length=10)


class PdfPasswordBody(Strict):
    configuration: ConnectionBody
    pdf_password: str = Field(min_length=1,max_length=200)


class DisconnectBody(Strict):
    revision: str = Field(min_length=1,max_length=100)


def connector_router(engine):
    service=engine.connectors
    router=APIRouter(prefix='/api/connectors',route_class=MemoryUploadRoute)

    @router.get('/status')
    def status():return {'enabled':service.enabled,'protocol_version':3}

    @router.get('/connections')
    def connections():return service.connections()

    @router.get('/connections/{key}/progress')
    def progress(key:str):return service.progress_status(key)

    @router.get('/costs')
    def cost_reports():return service.cost_reports()

    @router.post('/connections/{key}/costs/confirm')
    def confirm_cost(key:str,body:CostConfirm):return service.confirm_cost(key,body)

    @router.post('/connections')
    def configure(body:ConnectionBody):return service.configure(body)

    @router.post('/connections/pdf-password')
    def save_new_pdf_password(body:PdfPasswordBody):
        return service.save_pdf_password(body.configuration,body.pdf_password)

    @router.post('/connections/{key}/pdf-password')
    def save_pdf_password(key:str,body:PdfPasswordBody):
        return service.save_pdf_password(body.configuration,body.pdf_password,key)

    @router.post('/connections/{key}')
    def reconfigure(key:str,body:ConnectionBody):return service.configure(body,key)

    @router.post('/connections/{key}/credentials')
    def credentials(key:str,body:CredentialBody):
        return service.credentials(key,body.model_dump(exclude_unset=True))

    @router.get('/connections/{key}/baseline')
    def baseline(key:str):return service.baseline(key)

    @router.post('/connections/{key}/baseline')
    def save_baseline(key:str,body:BaselineBody):return service.save_baseline(key,body)

    @router.post('/connections/{key}/baseline/clear')
    def clear_baseline(key:str,body:BaselineClear):return service.clear_baseline(key,body)

    @router.post('/connections/{key}/baseline/parse-csv')
    async def parse_baseline_csv(key:str,file:UploadFile=File(...)):
        data=await file.read(2*1024*1024+1)
        return await asyncio.to_thread(service.parse_baseline_csv,key,data)

    @router.post('/connections/{key}/preview-file')
    async def preview_file(key:str,file:UploadFile=File(...),password:str=Form('',max_length=200)):
        c=service.connection(key)
        if c['kind']!='file':raise ConnectorError('INPUT')
        data=await file.read(12*1024*1024+1)
        return await asyncio.to_thread(service.preview,key,data=data,password=password)

    @router.post('/connections/{key}/preview')
    async def preview(key:str):return await asyncio.to_thread(service.preview,key)

    @router.post('/connections/{key}/cancel')
    def cancel(key:str):return service.cancel(key)

    @router.post('/connections/{key}/disconnect')
    def disconnect(key:str,body:DisconnectBody):return service.disconnect(key,body.revision)

    @router.post('/connections/{key}/logout-browser')
    def logout_browser(key:str,body:DisconnectBody):return service.logout_browser(key,body.revision)

    @router.post('/connections/{key}/schedule')
    def schedule(key:str,body:ScheduleBody):return service.schedule(key,body.schedule,body.revision)

    @router.post('/commit')
    def commit(body:CommitBody):return service.commit(body.preview_id,approve_quotes=body.approve_quotes,save_browser_session=body.save_browser_session)

    return router
