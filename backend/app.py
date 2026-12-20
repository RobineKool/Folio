import asyncio
import csv
import io
import secrets
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from decimal import Decimal, localcontext
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from .vault import Vault
from .installation import data_directory
from .models import Holding, Snapshot, Schedule, now
from .portfolio import dashboard, save_snapshot, record_observation, latest_snapshots
from .source_errors import StatementError, SyncError
from .reference_fx import sync_fx
from .mail_connection import MailConnectionBody, read as mailbox_profile, save as save_mailbox, inbox, identify_mail_client, destination, HOSTS
from .scheduler import next_run
from .backup import export_backup, preview_backup, restore_backup
from .windows import autostart_enabled, set_autostart
from .microsoft import MicrosoftAuth
from .network import API_NETWORK_KEY, ApiNetwork, api_settings, network_status
from .market import MarketEngine, MarketSettings
from .market_approvals import ApprovalBody,pending as pending_quotes,approve as approve_quotes
from .cash import CashBody, CashConflict, save_cash
from .instruments import EXPOSURES, LIQUIDITY
from .cost_review import CarryBody, CostConflict, status as cost_status, confirm_carry
from .mail_documents import certificate_accounts
from .tags import TagChange, AssignmentBody, TagError, TagConflict, read_catalog, public_catalog, change_catalog, assign_tags
from .identities import migrate as migrate_identities
from .adapters.metadata import LegacyAdapterMetadata
from .adapters.routes import adapter_router
from .adapters.migration import migrate_official
from .adapters.package import AdapterError
from .identities import stable, current_key
from .asset_visibility import VisibilityChange, inventory, change_visibility, restore_import
from .uploads import MemoryUploadRoute, RequestBodyLimit
from .legacy_connectors import LegacyConnectorRetired, legacy_router, validate_retained_manual
from .import_management import import_router
from .connector_v3.service import ConnectorService
from .connector_v3.routes import connector_router
from .connector_v3.errors import ConnectorError
from .sync_history import recent_events
from .updates import Updates

ROOT = Path(__file__).resolve().parent.parent
SOURCES = {'fx': '参考汇率 · ECB'}


class ReferenceConfigBody(BaseModel):
    schedule: Schedule = Field(default_factory=Schedule)


class Credentials(BaseModel):
    mailbox: MailConnectionBody | None = None
    api_key: str = Field(default='', max_length=300)
    api_secret: str = Field(default='', max_length=300)
    auth_code: str = Field(default='', max_length=300)
    pdf_password: str = Field(default='', max_length=200)
    licaitong_pdf_password: str | None = Field(default=None, max_length=200)


class OverrideBody(BaseModel):
    snapshot_id: str
    category: str
    risk: str
    cost: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False, max_digits=35)
    cost_mode: Literal['total', 'unit'] = 'total'
    cost_action: Literal['set', 'keep'] = 'set'
    risk_mode: Literal['auto', 'manual'] = 'manual'
    exposure: str | None = None
    liquidity: str | None = None


class CostBody(BaseModel):
    snapshot_id: str
    cost: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False, max_digits=35)
    cost_mode: Literal['total', 'unit'] = 'total'
    # Quick reconciliation also depends on the last manually confirmed cost.
    previous_cost_at: str | None = None


class ProfitBody(BaseModel):
    snapshot_id: str
    mode: Literal['amount', 'auto'] = 'amount'
    amount: Decimal | None = Field(default=None, allow_inf_nan=False, max_digits=35)


class BackupPassword(BaseModel):
    password: str = Field(min_length=12, max_length=300)


class StartupBody(BaseModel):
    enabled: bool


class MicrosoftLoginBody(BaseModel):
    client_id: str = Field(min_length=1, max_length=36)
    username: str = Field(min_length=3, max_length=180)


class MicrosoftPollBody(BaseModel):
    flow_id: str = Field(min_length=1, max_length=100)


class Engine:
    def __init__(self, vault, *, connectors_v3=True):
        self.vault = vault
        self.active = set()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.microsoft = MicrosoftAuth(vault)
        self.market = MarketEngine(vault)
        self.adapters = LegacyAdapterMetadata(vault, self.adapter_busy)
        self.connectors = ConnectorService(vault,enabled=connectors_v3,legacy_busy=self.adapter_busy)
        if vault.get('meta', 'identity_schema') != 2 or vault.get('meta', 'adapter_schema') != 1:
            vault.migration_backup(2)
            vault.migration_backup(3)
            with vault.transaction():
                migrate_identities(vault)
                migrate_official(self.adapters)

    def adapter_busy(self, ident):
        # Retained for migration coordination; the host has no legacy readers.
        return any(self.vault.get('adapter_connection', key, {}).get('adapter_id') == ident
            for key in self.adapters.active)

    def close(self):
        self.stop.set()
        self.connectors.close()
        self.market.stop = True

    def require_source(self, source):
        if source != 'fx':
            raise LegacyConnectorRetired()

    def source_available(self, source):
        return source == 'fx'

    def config(self, source):
        self.require_source(source)
        config = self.vault.get('config', source, {})
        return ReferenceConfigBody.model_validate(config).model_dump(mode='json')

    def configured(self, source):
        return source == 'fx'

    def list(self):
        item = self.reference_job()
        return [{**item, 'name': SOURCES['fx'], 'configured': True, 'running': 'fx' in self.active}]

    def trigger(self, source, *, manual=False, scheduled=False):
        self.require_source(source)
        with self.lock:
            if scheduled and self.config(source)['schedule']['mode'] == 'off':
                return False
            if source in self.active:
                return False
            self.active.add(source)
        threading.Thread(target=self.run, args=(source,), kwargs={'manual': manual}, daemon=True).start()
        return True

    def run(self, source, *, manual=False):
        # Platform execution belongs to ConnectorService. Reject legacy callers
        # before changing task state, even when invoked directly.
        self.require_source(source)
        state = self.vault.get('job', source, {})
        state.update(last_attempt=now(), message='正在同步…', status='running')
        self.vault.put('job', source, state)
        try:
            message = sync_fx(self.vault)
            state.update(last_success=now(), status='success', message=message, failures=0)
            record_observation(self.vault, self.vault.get('settings', 'general', {'base': 'USD'})['base'])
        except Exception as exc:
            message = str(exc) if isinstance(exc, SyncError) else '参考汇率更新未完成，保留上次成功数据。'
            state.update(status='error', message=message, failures=state.get('failures', 0) + 1)
        finally:
            state['finished_at'] = now()
            schedule = Schedule.model_validate(self.vault.get('config', source, {}).get('schedule', {}))
            upcoming = next_run(schedule, datetime.now(timezone.utc))
            state['next_run'] = upcoming.isoformat() if upcoming else None
            self.vault.put('job', source, state)
            self.vault.put('event', uuid.uuid4().hex, {'source': source, 'at': now(), 'status': state['status'], 'message': state['message']})
            with self.lock:
                self.active.discard(source)

    def reference_job(self):
        """Reference FX is a core service, outside platform connector execution."""
        return {'id':'fx','config':self.config('fx'),'state':self.vault.get('job','fx',{})}

    async def loop(self):
        # Legacy schedules stay intact as migration records. Only protocol 3
        # connections execute automatically; reference FX and market data are
        # shared core services. Do not enumerate native/platform task readers.
        item=self.reference_job()
        schedule=Schedule.model_validate(item['config']['schedule'])
        state=item['state']
        if schedule.mode!='off' and (not state.get('next_run') or not schedule.catch_up):
            state['next_run']=next_run(schedule,datetime.now(timezone.utc)).isoformat()
            self.vault.put('job','fx',state)
        while not self.stop.is_set():
            self.connectors.tick()
            self.market.tick()
            item=self.reference_job()
            due=item['state'].get('next_run')
            if item['config']['schedule']['mode']!='off' and due and datetime.fromisoformat(due)<=datetime.now(timezone.utc):
                self.trigger('fx',scheduled=True)
            await asyncio.sleep(5)


def create_app(vault=None, run_scheduler=True, desktop_feedback=False, desktop_url='http://127.0.0.1:8765/', connectors_v3=None,
               local_port=8765, instance_label=None):
    if type(local_port) is not int or not 1024<=local_port<=65535:
        raise ValueError('Invalid local port')
    if instance_label is not None and (not isinstance(instance_label,str) or not 1<=len(instance_label)<=120):
        raise ValueError('Invalid instance label')
    session_cookie='folio_session' if local_port==8765 else 'folio_session_'+str(local_port)
    vault = vault or Vault(data_directory(ROOT))
    engine = Engine(vault,connectors_v3=True if connectors_v3 is None else connectors_v3)
    if desktop_feedback:
        from .desktop_feedback import NoticeFactory
        engine.connectors.feedback = NoticeFactory(desktop_url)
    token = secrets.token_urlsafe(40)
    previews = {}

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(engine.loop()) if run_scheduler else None
        yield
        engine.close()
        if task:
            task.cancel()

    app = FastAPI(title='持仓簿', docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.router.route_class = MemoryUploadRoute
    app.add_middleware(RequestBodyLimit)
    app.state.vault, app.state.engine = vault, engine
    updates = app.state.updates = Updates(vault)

    @app.get('/api/updates')
    def update_status():
        return updates.status()

    @app.post('/api/updates/settings')
    def update_settings(body: StartupBody):
        updates.configure(body.enabled)
        return updates.start(automatic=True) if body.enabled else updates.status()

    @app.post('/api/updates/check')
    def check_for_updates():
        return updates.start()

    @app.post('/api/updates/download')
    def download_update():
        return updates.start(download=True)

    app.include_router(adapter_router(engine))
    app.include_router(legacy_router(engine))
    app.include_router(import_router(engine))
    app.include_router(connector_router(engine))

    @app.middleware('http')
    async def local_security(request: Request, call_next):
        host = request.headers.get('host', '')
        allowed_hosts=(f'127.0.0.1:{local_port}',f'localhost:{local_port}','testserver')
        if local_port==8765:allowed_hosts+=('127.0.0.1','localhost')
        if host not in allowed_hosts:
            return JSONResponse({'detail': '仅允许本机访问。'}, status_code=403)
        origin = request.headers.get('origin')
        if origin and origin != 'http://' + host:
            return JSONResponse({'detail': '拒绝跨站请求。'}, status_code=403)
        if request.headers.get('sec-fetch-site') in ('cross-site', 'same-site'):
            return JSONResponse({'detail': '请直接打开本机应用。'}, status_code=403)
        if request.url.path.startswith('/api/') and request.url.path != '/api/bootstrap':
            if not secrets.compare_digest(request.cookies.get(session_cookie, ''), token):
                return JSONResponse({'detail': '请刷新本机页面后重试。'}, status_code=401)
            if request.method not in ('GET', 'HEAD') and not secrets.compare_digest(request.headers.get('x-folio-token', ''), token):
                return JSONResponse({'detail': '请求校验失败，请刷新页面。'}, status_code=403)
        response = await call_next(request)
        response.headers.update({'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"})
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # FastAPI's default response can echo submitted secret fields in `input`.
        return JSONResponse({'detail': '输入格式有误，请检查日期、数量、金额和必填项。'}, status_code=422)

    @app.exception_handler(LegacyConnectorRetired)
    async def legacy_retired(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=410)

    @app.exception_handler(ValueError)
    async def value_error(request, exc):
        return JSONResponse({'detail': str(exc) if isinstance(exc, (StatementError, SyncError, AdapterError, ConnectorError)) else '输入数据无效。'}, status_code=400)

    @app.get('/api/bootstrap')
    def bootstrap():
        from .adapters.schema import APP_VERSION
        result = JSONResponse({'token': token, 'version': APP_VERSION, 'settings': vault.get('settings', 'general', {'base': 'USD'}), 'security': 'Windows DPAPI + AES-256-GCM',
            'instance_label':instance_label})
        result.set_cookie(session_cookie, token, httponly=True, samesite='strict', path='/')
        return result

    @app.post('/api/backup/export')
    def backup_export(body: BackupPassword):
        try:
            data = export_backup(vault, body.password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return Response(data, media_type='application/octet-stream', headers={'Content-Disposition': 'attachment; filename="folio-backup.folio"'})

    @app.post('/api/backup/preview')
    async def backup_preview(file: UploadFile = File(...), password: str = Form(...)):
        # Read-only: the same decryption and checks as restore, then counts of new and existing records.
        data = await file.read(12 * 1024 * 1024 + 1)
        try:
            return preview_backup(vault, data, password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.post('/api/backup/restore')
    async def backup_restore(file: UploadFile = File(...), password: str = Form(...)):
        if engine.active or engine.adapters.active or engine.connectors.active or engine.market.running:
            raise HTTPException(409, '请等待同步结束再恢复备份。')
        data = await file.read(12 * 1024 * 1024 + 1)
        try:
            return restore_backup(vault, data, password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get('/api/dashboard')
    def get_dashboard(base: Literal['USD', 'CNY', 'HKD', 'SGD'] = 'USD'):
        state = dashboard(vault, base)
        state['platforms'] = vault.all('platform')
        state['installed_adapters'] = [p['id'] for p in vault.all('connector_package') if engine.connectors.enabled and p.get('installed') and p.get('enabled') and vault.get('connector_blob', p['active'])]
        state['history'] = sorted([x for x in vault.all('observation') if x['base'] == base], key=lambda x: x['date'])[-180:]
        state['jobs'] = engine.list()
        state['events'] = recent_events(vault)
        state['market'] = engine.market.status()
        return state

    @app.get('/api/assets/manage')
    def manage_assets():
        return inventory(vault)

    @app.post('/api/assets/visibility')
    def set_asset_visibility(body: VisibilityChange):
        try:
            return change_visibility(vault, body)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get('/api/tags')
    def get_tags():
        return public_catalog(read_catalog(vault))

    @app.post('/api/tags')
    def edit_tags(body: TagChange):
        try:
            return change_catalog(vault, body)
        except TagError as exc:
            raise HTTPException(409 if isinstance(exc, TagConflict) else 400, str(exc)) from None

    @app.post('/api/holdings/{key}/tags')
    def holding_tags(key: str, body: AssignmentBody):
        try:
            return assign_tags(vault, key, body)
        except TagError as exc:
            raise HTTPException(409 if isinstance(exc, TagConflict) else 400, str(exc)) from None

    @app.get('/api/market')
    def market_status():
        return engine.market.status()

    @app.get('/api/costs')
    def get_costs():
        return cost_status(vault)

    @app.post('/api/costs/carry')
    def carry_cost(body: CarryBody):
        try:
            confirm_carry(vault, body)
        except CostConflict as exc:
            raise HTTPException(409, str(exc)) from None
        return {'ok': True}

    @app.post('/api/market/settings')
    def market_settings(body: MarketSettings):
        engine.market.configure(body)
        return {'ok': True}

    @app.post('/api/market/refresh')
    def market_refresh():
        return {'started': engine.market.trigger()}

    @app.get('/api/market/approvals')
    def quote_approvals():
        return pending_quotes(vault)

    @app.post('/api/market/approvals')
    def save_quote_approvals(body:ApprovalBody):
        try:return approve_quotes(vault,body)
        except ValueError as exc:raise HTTPException(409,str(exc)) from None

    @app.get('/api/cash')
    def cash_accounts():
        return {'accounts': vault.all('cash_account')}

    @app.post('/api/cash')
    def cash_create(body: CashBody):
        return save_cash(vault, body)

    @app.post('/api/cash/{key}')
    def cash_update(key: str, body: CashBody):
        try:
            return save_cash(vault, body, key)
        except CashConflict as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post('/api/settings/base')
    def set_base(base: Literal['USD', 'CNY', 'HKD', 'SGD']):
        vault.put('settings', 'general', {'base': base})
        record_observation(vault, base)
        return {'ok': True}

    def preview(snap):
        latest_snapshots(vault)
        for key in list(previews):
            if previews[key][0] < time.monotonic() - 900:
                del previews[key]
        if len(previews) >= 20:
            previews.pop(next(iter(previews)))
        key = secrets.token_urlsafe(24)
        account_id = snap.account_id or stable('legacy-account', snap.source, snap.account)
        current = vault.get('current', current_key({'account_id': account_id, 'partition_id': snap.partition_id}))
        previews[key] = (time.monotonic(), snap, current['id'] if current else None)
        return {'preview_id': key, 'snapshot': snap.model_dump(mode='json')}

    @app.post('/api/import/manual')
    def manual(snap: Snapshot):
        snap.adapter, snap.connection_id, snap.supersedes = None, None, None
        snap.summary = {}
        if snap.account_id:
            account = vault.get('account', snap.account_id)
            if not account or snap.partition_id not in account['partitions']:
                raise HTTPException(400, '目标账户或分区不匹配。')
            current = next((s for s in latest_snapshots(vault) if s.get('account_id') == account['id'] and s.get('partition_id', 'holdings') == snap.partition_id), None)
            from .legacy_portfolio import import_source
            snap.source = current['source'] if current else account.get('legacy_source', import_source(account['platform_id']))
            snap.platform_id = account['platform_id']
            snap.account = account.get('legacy_account', account['id'])
        else:
            if snap.source != 'manual':
                raise LegacyConnectorRetired()
            snap.platform_id, snap.partition_id = None, 'holdings'
        if snap.as_of > datetime.now(timezone.utc):
            raise HTTPException(400, '持仓时间不能晚于现在。')
        validate_retained_manual(snap)
        snap.method, snap.source_hash = 'manual', None
        if snap.account_id:
            from .connector_v3.manual import bind
            snap.summary=bind(engine.connectors,snap)
            if snap.summary.get('manual_coverage'):
                snap.warnings.append('本次手动录入为“'+snap.summary['manual_coverage']['label']+'”的完整持仓；确认后按此范围更新，不代表已核验来源账户。')
        # Recheck method-dependent invariants after normalising caller metadata.
        # Unknown quantities are valid only for the dedicated web reader.
        return preview(Snapshot.model_validate(snap.model_dump()))

    @app.post('/api/import/csv')
    async def import_csv(file: UploadFile = File(...), source: str = Form(...), account: str = Form(...), as_of: str = Form(...), account_id: str | None = Form(None), partition_id: str = Form('holdings')):
        content = await file.read(2 * 1024 * 1024 + 1)
        if len(content) > 2 * 1024 * 1024:
            raise HTTPException(400, 'CSV 不得超过 2 MB。')
        try:
            rows = list(csv.DictReader(io.StringIO(content.decode('utf-8-sig'))))
            if not rows or len(rows) > 1000:
                raise ValueError()
            holdings = []
            for row in rows:
                clean = {k: (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k and v not in (None, '')}
                holdings.append(Holding.model_validate(clean))
            snap = Snapshot(source=source, account=account, account_id=account_id, partition_id=partition_id, as_of=as_of, holdings=holdings)
        except Exception:
            raise HTTPException(400, 'CSV 格式有误，请使用下载的 UTF-8 模板，保留英文列名与类型代码。') from None
        return manual(snap)

    @app.get('/api/import/template')
    def template():
        content = 'symbol,name,category,risk,currency,quantity,price,value,cost,note\n'
        return Response('\ufeff' + content, media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename="holdings-template.csv"'})

    @app.post('/api/import/commit/{key}')
    def commit(key: str):
        item = previews.get(key)
        if not item or item[0] < time.monotonic() - 900:
            raise HTTPException(400, '预览已过期，请重新导入。')
        snap = item[1]
        with vault.transaction():
            if snap.account_id and not vault.get('account', snap.account_id):
                raise HTTPException(409, '账户已清除，请重新创建账户并导入。')
            account_id = snap.account_id or stable('legacy-account', snap.source, snap.account)
            current = vault.get('current', current_key({'account_id': account_id, 'partition_id': snap.partition_id}))
            if (current['id'] if current else None) != item[2]:
                raise HTTPException(400, '账户已更新，请重新预览。')
            if snap.summary.get('manual_coverage'):
                from .connector_v3.manual import bind
                if bind(engine.connectors,snap)!=snap.summary:
                    raise HTTPException(409, '适配包或持仓范围已变化，请重新预览手动持仓。')
            result = save_snapshot(vault, snap)
            restore_import(vault, result)
        del previews[key]
        record_observation(vault, vault.get('settings', 'general', {'base': 'USD'})['base'])
        return result

    @app.post('/api/holdings/{key}/profit')
    def update_profit(key: str, body: ProfitBody):
        from .profit import save_manual_profit
        with vault.transaction():
            holding = next((h for h in dashboard(vault)['holdings'] if h['id'] == key and h['snapshot_id'] == body.snapshot_id), None)
            if holding is None:
                raise HTTPException(409, '持仓已更新，请刷新后再修改盈亏。')
            if holding['excluded'] or holding['hidden_by_default'] or holding['category'] == 'cash' or holding['symbol'].startswith('ROUNDING'):
                raise HTTPException(400, '现金或对账记录不单独维护投资盈亏。')
            if body.mode == 'amount' and body.amount is None:
                raise HTTPException(422, '请填写盈亏金额，或选择恢复自动计算。')
            save_manual_profit(vault, holding, 'amount', body.amount if body.mode == 'amount' else None)
        return {'ok': True}

    @app.post('/api/holdings/{key}/cost')
    def update_cost(key: str, body: CostBody):
        with vault.transaction():
            holding = next((h for h in dashboard(vault)['holdings'] if h['id'] == key and h['snapshot_id'] == body.snapshot_id), None)
            if holding is None:
                raise HTTPException(409, '持仓已更新，请刷新后再修改成本。')
            if body.previous_cost_at is not None and (
                not holding['pnl_needs_review'] or (holding.get('pnl_manual') or {}).get('at') != body.previous_cost_at
            ):
                raise HTTPException(409, '成本已重新核对，请刷新后查看最新成本。')
            if holding['excluded'] or holding['category'] == 'cash' or holding['symbol'].startswith('ROUNDING.'):
                raise HTTPException(400, '现金或对账记录不单独维护投资成本。')
            cost = body.cost
            if cost is not None and body.cost_mode == 'unit':
                if holding['quantity'] is None or Decimal(holding['quantity']) <= 0:
                    raise HTTPException(400, '持仓数量必须大于零才能按单位成本录入。')
                with localcontext() as context:
                    context.prec = 72
                    cost *= Decimal(holding['quantity'])
            try:
                Holding(symbol='validation', name='', quantity=0, currency=holding['currency'], cost=cost)
            except ValidationError:
                raise HTTPException(400, '换算后的总成本超出可保存的数值精度，请核对成本与数量。') from None
            previous = vault.get('override', key)
            value = {**(previous or {}), 'snapshot_id': body.snapshot_id,
                     'cost': str(cost) if cost is not None else None,
                     'cost_source': 'manual' if cost is not None else 'unknown',
                     'cost_note': '人工核对的当前持仓成本。' if cost is not None else '缺少成本依据。'}
            vault.put('override_history', uuid.uuid4().hex, {'holding': key, 'previous': previous, 'next': value, 'at': now()})
            vault.put('override', key, value)
            from .profit import save_manual_profit
            save_manual_profit(vault, holding, 'unit_cost' if body.cost_mode == 'unit' else 'total_cost', body.cost)
        return {'ok': True}

    @app.post('/api/holdings/{key}')
    def override(key: str, body: OverrideBody):
        with vault.transaction():
            return apply_override(key, body)

    def apply_override(key: str, body: OverrideBody):
        # Reuse domain validation for allowed classifications and finite costs.
        Holding(symbol='validation', name='', quantity=0, currency='USD', category=body.category, risk=body.risk, cost=body.cost)
        if body.exposure is not None and body.exposure not in EXPOSURES:
            raise HTTPException(400, '未知资产敞口分类。')
        if body.liquidity is not None and body.liquidity not in LIQUIDITY:
            raise HTTPException(400, '未知资金性质。')
        current = dashboard(vault)['holdings']
        holding = next((h for h in current if h['id'] == key and h['snapshot_id'] == body.snapshot_id), None)
        if holding is None:
            raise HTTPException(409, '持仓已更新，请刷新后再编辑。')
        if holding.get('exclusion_reason') in ('earn_receipt','representation_receipt'):
            raise HTTPException(409, '该凭证记录仅用于对账，已由对应资产统计；请在对应资产上维护成本。')
        value = body.model_dump(mode='json', exclude_none=True)
        cost = body.cost
        if cost is not None and body.cost_mode == 'unit':
            if holding['quantity'] is None or Decimal(holding['quantity']) <= 0:
                raise HTTPException(400, '持仓数量必须大于零才能按单位成本录入。')
            cost *= Decimal(holding['quantity'])
        Holding(symbol='validation', name='', quantity=0, currency='USD', cost=cost)
        previous = vault.get('override', key)
        if body.cost_action == 'set':
            value['cost'] = str(cost) if cost is not None else None
        else:
            value.pop('cost', None)
            if previous and previous.get('snapshot_id') == body.snapshot_id and 'cost' in previous:
                for field in ('cost', 'cost_source', 'cost_note'):
                    if field in previous:
                        value[field] = previous[field]
        vault.put('override_history', uuid.uuid4().hex, {'holding': key, 'previous': previous, 'next': value, 'at': now()})
        vault.put('override', key, value)
        if body.cost_action == 'set':
            from .profit import save_manual_profit
            save_manual_profit(vault, holding, 'unit_cost' if body.cost_mode == 'unit' else 'total_cost', body.cost)
        return {'ok': True}

    @app.get('/api/connections')
    def connections():
        route = network_status(api_settings(vault))
        return {'jobs': engine.list(), 'mail_connection': mailbox_profile(vault), 'api_network': route, 'binance_network': route, 'microsoft': engine.microsoft.status(), 'autostart': autostart_enabled(ROOT), 'credentials': {kind: {key: bool(value) for key, value in vault.get('secret', kind, {}).items()} for kind in ('binance', 'mail')}, 'usmart_accounts': [s['account'] for s in latest_snapshots(vault) if s['source'] == 'usmart'], 'licaitong_accounts': certificate_accounts(vault)}

    @app.post('/api/settings/binance-network', include_in_schema=False)
    @app.post('/api/settings/api-network')
    def set_api_network(body: ApiNetwork):
        with engine.lock, engine.connectors.lock, engine.market.lock, vault.lock:
            if engine.connectors.active or engine.market.running:
                raise HTTPException(409, '请等待连接器读取或行情更新结束后再修改网络设置。')
            vault.put('settings', API_NETWORK_KEY, body.model_dump())
        return network_status(body.model_dump())

    def require_mail_idle():
        if any(vault.get('connector_connection', key, {}).get('kind') == 'mail' for key in engine.connectors.active):
            raise HTTPException(409, '请等待邮箱同步结束后再修改授权或邮箱设置。')

    @app.post('/api/mail/connection')
    def mail_connection(body: MailConnectionBody):
        with engine.lock, engine.connectors.lock:
            require_mail_idle()
            with engine.microsoft.lock:
                engine.microsoft.flow = None
            profile = save_mailbox(vault, body.model_dump())
        return {'ok': True, 'profile':profile}

    @app.post('/api/mail/test')
    def test_mail(body: MailConnectionBody):
        with vault.transaction():
            config = mailbox_profile(vault)
            if body.profile() != config or body.mail_provider != 'imap':
                raise HTTPException(409, '请先保存当前 IMAP 配置。')
            secret = vault.get('secret', 'mail', {})
        try:
            with inbox(config, secret, identify_mail_client):
                return {'ok': True}
        except SyncError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.post('/api/microsoft/start')
    def microsoft_start(body: MicrosoftLoginBody):
        with engine.lock, engine.connectors.lock:
            require_mail_idle()
            return engine.microsoft.start(body.client_id, body.username)

    @app.post('/api/microsoft/poll')
    def microsoft_poll(body: MicrosoftPollBody):
        with engine.lock, engine.connectors.lock:
            require_mail_idle()
            return engine.microsoft.poll(body.flow_id)

    @app.post('/api/microsoft/cancel')
    def microsoft_cancel(body: MicrosoftPollBody):
        engine.microsoft.cancel(body.flow_id)
        return {'ok': True}

    @app.delete('/api/microsoft/connection')
    def microsoft_disconnect():
        with engine.lock, engine.connectors.lock:
            require_mail_idle()
            engine.microsoft.disconnect()
        return {'ok': True}

    @app.get('/api/microsoft/guide')
    def microsoft_guide():
        return FileResponse(ROOT / 'docs/outlook-setup.md', media_type='text/plain; charset=utf-8')

    @app.post('/api/settings/autostart')
    def startup(body: StartupBody):
        try:
            set_autostart(ROOT, body.enabled)
            return {'enabled': autostart_enabled(ROOT)}
        except OSError:
            raise HTTPException(400, '无法更新 Windows 登录启动项，请检查当前用户权限。') from None

    @app.post('/api/credentials/{kind}')
    def credentials(kind: Literal['binance', 'mail'], body: Credentials):
        if kind == 'binance' or body.pdf_password or body.licaitong_pdf_password is not None:
            raise LegacyConnectorRetired()
        with engine.lock, engine.connectors.lock:
            require_mail_idle()
            existing = vault.get('secret', 'mail', {})
            if body.auth_code:
                config = mailbox_profile(vault)
                if body.mailbox:
                    if body.mailbox.profile() != config or body.mailbox.mail_provider != 'imap':
                        raise HTTPException(409, '邮箱配置已更改，请重新打开设置并核对服务器。')
                elif config.get('host') and (config['host'] not in HOSTS or config.get('port') or config.get('security') or config.get('login')):
                    raise HTTPException(409, '请先核对当前 IMAP 服务器。')
                existing['mail_target'] = destination(config)
                existing['auth_code'] = body.auth_code
            vault.put('secret', 'mail', existing)
        return {'ok': True}

    @app.delete('/api/credentials/{kind}')
    def clear_credentials(kind: Literal['binance', 'mail']):
        with engine.lock, engine.connectors.lock:
            if kind == 'mail':
                require_mail_idle()
                existing = vault.get('secret', 'mail', {})
                existing.pop('auth_code', None)
                existing.pop('mail_target', None)
                vault.put('secret', 'mail', existing)
                engine.microsoft.disconnect()
            else:
                # Explicit removal of retained old credentials is still allowed.
                vault.delete('secret', kind)
        return {'ok': True}

    @app.post('/api/connections/{source}')
    def configure(source: str, body: ReferenceConfigBody):
        engine.require_source(source)
        with engine.lock:
            if source in engine.active:
                raise HTTPException(409, '请等待参考汇率同步结束后再修改计划。')
            vault.put('config', source, body.model_dump(mode='json'))
            state = vault.get('job', source, {})
            upcoming = next_run(body.schedule, datetime.now(timezone.utc))
            state['next_run'] = upcoming.isoformat() if upcoming else None
            vault.put('job', source, state)
        return {'ok': True}

    @app.post('/api/sync/{source}')
    def sync(source: str):
        return {'started': engine.trigger(source, manual=True)}

    if (ROOT / 'frontend/dist/assets').exists():
        app.mount('/assets', StaticFiles(directory=ROOT / 'frontend/dist/assets'), name='assets')

    @app.get('/')
    def index():
        file = ROOT / 'frontend/dist/index.html'
        if not file.exists():
            return JSONResponse({'detail': '请先构建前端。'}, status_code=503)
        return FileResponse(file)

    return app
