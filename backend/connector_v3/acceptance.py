"""Explicit local acceptance harness; never serves or mutates the source vault."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from ..models import Schedule
from ..vault import Vault

LABEL='阶段三验收 · 独立数据副本 · 原程序数据不受影响'
MARKER='connector-stage3-acceptance.json'
STAGES={3:('阶段三',8793),4:('阶段四',8794),5:('阶段五',8795)}


def stage_settings(stage):
    if type(stage) is not int or stage not in STAGES:raise ValueError('不支持的验收阶段。')
    title,port=STAGES[stage]
    return title+'验收 · 独立数据副本 · 原程序数据不受影响',f'connector-stage{stage}-acceptance.json',port


def prepare_copy(source,target):
    source=Path(source).resolve(strict=True);target=Path(target).resolve()
    if target==source or target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError('验收目录必须与原数据目录分开。')
    if target.exists():raise ValueError('验收目录已存在；请直接启动，或另选一个新目录。')
    database=source/'portfolio.sqlite3';key=source/'key.dpapi'
    if not database.is_file() or not key.is_file():raise ValueError('原目录缺少加密数据库或 Windows 用户密钥。')
    protected=key.read_bytes()
    target.mkdir(parents=True)
    # Online SQLite backup includes committed WAL pages without changing source
    # application settings. No decoded portfolio or credentials are exported.
    with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as original:
        with sqlite3.connect(target/'portfolio.sqlite3') as destination:
            original.backup(destination,pages=128)
    if key.read_bytes()!=protected:raise ValueError('复制期间原密钥发生变化，请保留原目录并重新准备。')
    (target/'key.dpapi').write_bytes(protected)


def pause_copied_tasks(vault):
    """Keep prior schedules for migration; no copied connection can auto-run."""
    with vault.transaction():
        for kind in ('config','adapter_connection','connector_connection'):
            for key,payload in vault.db.execute('SELECT id,payload FROM records WHERE kind=?',(kind,)).fetchall():
                value=vault._decode(kind,key,payload)
                if value.get('schedule'):
                    if value['schedule'].get('mode','off')!='off':value['pending_schedule']=value['schedule']
                    value['schedule']=Schedule().model_dump()
                if kind!='config':
                    value['verified']=False
                    if kind=='connector_connection':value['grant']=None
                vault.put(kind,key,value)
        for kind in ('adapter','connector_package'):
            for value in vault.all(kind):
                value['enabled']=False;vault.put(kind,value['id'],value)
        # Market settings default to an interval even when no row was saved.
        from ..market import MarketSettings
        market=MarketSettings.model_validate(vault.get('settings','market',{})).model_dump(mode='json')
        market['schedule']['mode']='off';vault.put('settings','market',market)


def create_acceptance_app(vault,port=None,*,scheduler=True,feedback=True,stage=3):
    label,_,default_port=stage_settings(stage)
    port=port if port is not None else default_port
    from ..app import create_app
    return create_app(vault,run_scheduler=scheduler,desktop_feedback=feedback,connectors_v3=True,
        desktop_url=f'http://127.0.0.1:{port}/',local_port=port,
        instance_label=label)


def main(argv=None):
    parser=argparse.ArgumentParser(description='阶段三至五独立验收实例，不启动安装器。')
    parser.add_argument('--data',required=True,help='专用验收数据目录；不能使用正式数据目录')
    parser.add_argument('--clone',help='只读复制已有 data 目录；目标必须尚不存在')
    parser.add_argument('--empty',action='store_true',help='创建空验收库；不能与 --clone 同用')
    parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--port',type=int,help='默认依阶段使用 8793 / 8794 / 8795')
    parser.add_argument('--stage',type=int,choices=sorted(STAGES),default=3)
    args=parser.parse_args(argv)
    target=Path(args.data).resolve()
    _,marker_name,default_port=stage_settings(args.stage)
    port=args.port if args.port is not None else default_port
    marker_value={'kind':f'stage{args.stage}','version':1}
    if not 1024<=port<=65535 or port==8765:raise ValueError('请为验收实例使用独立本机端口。')
    if args.clone and args.empty:raise ValueError('只能选择复制或空库。')
    initial=bool(args.clone or args.empty)
    if args.clone:prepare_copy(args.clone,target)
    elif args.empty:
        target.mkdir(parents=True,exist_ok=False)
    else:
        # Validate before opening Vault/Engine: their schema initialization writes
        # to the database, so a marker's mere existence is not enough.
        try:marker=json.loads((target/marker_name).read_text(encoding='utf-8'))
        except (OSError,ValueError):raise ValueError('此目录未被标记为验收副本，拒绝启动。') from None
        if (not isinstance(marker,dict) or set(marker)!=set(marker_value) or
                type(marker['version']) is not int or marker!=marker_value):raise ValueError('验收标记无效。')
    vault=Vault(target)
    app=None
    try:
        app=create_acceptance_app(vault,port,stage=args.stage)
        if initial:
            pause_copied_tasks(vault)
            (target/marker_name).write_text(json.dumps(marker_value,ensure_ascii=False),encoding='utf-8')
        if args.prepare_only:return
        import uvicorn
        print(f'Acceptance: http://127.0.0.1:{port}/',flush=True)
        uvicorn.run(app,host='127.0.0.1',port=port,access_log=False,log_level='warning')
    finally:
        if app is not None:
            engine=app.state.engine
            engine.close()
        vault.db.close()


if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    sys.stdout.reconfigure(encoding='utf-8');sys.stderr.reconfigure(encoding='utf-8')
    try:main()
    except Exception as exc:
        # Do not print record contents or credentials if a local store is invalid.
        print('验收实例未启动：'+(str(exc) if isinstance(exc,ValueError) else type(exc).__name__),file=sys.stderr)
        raise SystemExit(1)
