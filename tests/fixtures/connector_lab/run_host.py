"""Run only an explicitly frozen copy against a new synthetic data directory."""
import argparse
import json
from pathlib import Path
import os
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--host',required=True,type=Path);parser.add_argument('--data',required=True,type=Path);parser.add_argument('--port',type=int,default=8796)
    parser.add_argument('--manifest-sha256',required=True)
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args();root=args.host.resolve(strict=True);requested=args.data.absolute();data=requested.parent.resolve(strict=True)/requested.name
    marker=data/'STAGE7_SYNTHETIC.json'
    identity=dict(kind='connector-stage7-synthetic',manifest_sha256=args.manifest_sha256,personal_data=False,port=args.port)
    if data.exists():
        if not args.resume or not marker.is_file() or json.loads(marker.read_text(encoding='utf-8'))!=identity:
            raise RuntimeError('Use a new directory or resume the exact owned synthetic profile')
    elif args.resume:raise RuntimeError('Synthetic resume profile is missing')
    if data.is_relative_to(root):raise RuntimeError('Keep synthetic data outside frozen host files')
    if args.port in (8765,8794):raise RuntimeError('Use an independent acceptance port')
    manifest=json.loads((root/'FROZEN_HOST.json').read_text(encoding='utf-8'))
    if manifest['constraints']['release'] or manifest['constraints']['personal_data_copied']:raise RuntimeError('Unexpected host profile')
    from freeze_host import verify
    verify(root,expected_manifest=args.manifest_sha256)
    os.environ['PYTHONDONTWRITEBYTECODE']='1';sys.dont_write_bytecode=True;sys.path.insert(0,str(root));os.chdir(root)
    import backend.app
    if not Path(backend.app.__file__).resolve().is_relative_to(root):raise RuntimeError('Wrong host loaded')
    from backend.vault import Vault
    import uvicorn
    if not data.exists():
        data.mkdir()
        with marker.open('x',encoding='utf-8') as out:json.dump(identity,out)
    vault=Vault(data)
    vault.put('settings','market',{'schedule':{'mode':'off'}})
    app=backend.app.create_app(vault,run_scheduler=True,connectors_v3=True,local_port=args.port,
        instance_label='阶段七 · 独立开发验收（全部为合成数据）')
    print('Frozen development host; synthetic data only; port '+str(args.port),flush=True)
    try:uvicorn.run(app,host='127.0.0.1',port=args.port,access_log=False,log_level='warning')
    finally:vault.db.close()


if __name__=='__main__':main()
