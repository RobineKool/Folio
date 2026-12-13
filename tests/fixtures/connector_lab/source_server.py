"""Standalone synthetic origin. No portfolio imports, personal data or write API."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape
from pathlib import Path
import threading
from urllib.parse import parse_qs,urlsplit

DEFAULT=dict(api='v1',web='v1',desktop='v1',identity='same',api_fault='none',web_fault='none',desktop_fault='none')
CHOICES={'api':{'v1','v2'},'web':{'v1','v2'},'desktop':{'v1','v2'},'identity':{'same','changed'},
    'api_fault':{'none','short','duplicate','changed','empty'},'web_fault':{'none','short','empty'},
    'desktop_fault':{'none','hidden','crosscheck','missing'}}
ROWS=[dict(asset='SYNTHA',quantity='1.2300'),dict(asset='SYNTHB',quantity='2'),dict(asset='SYNTHC',quantity='0.50')]


def state(path):
    if path.stat().st_size>4096:raise ValueError('Invalid synthetic state')
    value=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value,dict) or set(value)-DEFAULT.keys() or any(v not in CHOICES[k] for k,v in value.items()):
        raise ValueError('Invalid synthetic state')
    return {**DEFAULT,**value}


def web_page(config):
    second=config['web']=='v2';short=config['web_fault']=='short';empty=config['web_fault']=='empty'
    subject='SYNTHETIC-WEB-ACCOUNT-001' if config['identity']=='same' else 'SYNTHETIC-WEB-OTHER-002'
    ids=('holder','totals','positions') if second else ('identity','summary','assets')
    classes=('holder-id','nav-total','row-count','asset','code','label','amount') if second else ('subject','total','count','row','symbol','name','value')
    records=[] if empty else [('SYNTHA','合成甲','100.10'),('SYNTHB','合成乙','25.20')]
    shown=records[:1] if short else records
    rows=''.join(f'<div class="{classes[3]}"><span class="{classes[4]}">{escape(code)}</span><span class="{classes[5]}">{escape(name)}</span><span class="{classes[6]}">{value}</span></div>' for code,name,value in shown)
    marker='<span class="empty">EMPTY</span>' if empty else ''
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Synthetic Portfolio Web</title>
<style>body{{font:18px sans-serif;margin:3rem;max-width:42rem;background:#eef4fa;color:#123}}section{{margin:1.5rem 0;padding:1rem;background:white}}span{{display:inline-block;margin-right:1rem}}</style>
<h1>独立开发验收 · 合成网页</h1><p>全部账户与金额都是测试数据，来源版本 {config['web']}。</p><p id="loaded">loaded</p>
<section id="{ids[0]}">Account <span class="{classes[0]}">{subject}</span></section>
<section id="{ids[1]}">USD <span class="{classes[1]}">{'0.00' if empty else '125.30'}</span> / rows <span class="{classes[2]}">{len(records)}</span>{marker}</section>
<section id="{ids[2]}">{rows}</section></html>'''.encode('utf-8')


def handler(state_path):
    lock=threading.Lock();counts={'inventory':0}
    class Handler(BaseHTTPRequestHandler):
        server_version='SyntheticConnectorLab/1'
        def log_message(self,*args):pass  # No headers, credentials or payload logs.
        def send(self,code,body,kind='application/json'):
            if not isinstance(body,bytes):body=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode('utf-8')
            self.send_response(code);self.send_header('Content-Type',kind+'; charset=utf-8')
            self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store')
            self.end_headers();self.wfile.write(body)
        def do_GET(self):
            parsed=urlsplit(self.path)
            try:config=state(state_path)
            except (OSError,ValueError,TypeError):return self.send(503,{'error':'synthetic state unavailable'})
            if parsed.path=='/health':return self.send(200,{'source':'synthetic-only','schema':1})
            if parsed.path=='/assets' and not parsed.query:return self.send(200,web_page(config),'text/html')
            if parsed.path not in ('/v1/identity','/v1/holdings','/v2/session','/v2/inventory'):return self.send(404,{'error':'not found'})
            if self.headers.get('X-Readonly-Key')!='SYNTHETIC-API-KEY':return self.send(401,{'error':'synthetic key required'})
            second=parsed.path.startswith('/v2/')
            if (config['api']=='v2')!=second:return self.send(410,{'error':'synthetic source version changed'})
            subject='SYNTHETIC-API-ACCOUNT-001' if config['identity']=='same' else 'SYNTHETIC-API-OTHER-002'
            if parsed.path in ('/v1/identity','/v2/session'):
                if parsed.query:return self.send(400,{'error':'invalid query'})
                with lock:counts['inventory']=0
                return self.send(200,{'ok':True,'owner':subject,'readonly':True} if second else {'success':True,'accountId':subject,'readOnly':True})
            query=parse_qs(parsed.query,keep_blank_values=True)
            expected={'index','batch'} if second else {'page','limit'}
            if set(query)!=expected or any(len(v)!=1 for v in query.values()):return self.send(400,{'error':'invalid query'})
            key='index' if second else 'page';size=1 if second else 2;first=0 if second else 1
            value=query[key][0]
            if not value.isascii() or not value.isdecimal() or query['batch' if second else 'limit']!=[str(size)]:return self.send(400,{'error':'invalid page'})
            page=int(value)
            if not first<=page<first+4:return self.send(400,{'error':'page outside contract'})
            rows=[dict(r) for r in ROWS] if config['api_fault']!='empty' else []
            with lock:counts['inventory']+=1;number=counts['inventory']
            if config['api_fault']=='changed' and number>2 and rows:rows[0]['quantity']='9'
            if config['api_fault']=='duplicate' and len(rows)>1:rows[1]['asset']=rows[0]['asset']
            begin=(page-first)*size;items=rows[begin:begin+size]
            if config['api_fault']=='short' and items:items.pop()
            if second:
                return self.send(200,dict(ok=True,owner=subject,index=page,count=len(rows),positions=[dict(code=r['asset'],units=r['quantity']) for r in items]))
            return self.send(200,dict(success=True,accountId=subject,page=page,total=len(rows),items=items))
        def do_POST(self):self.send(405,{'error':'read-only source'})
        do_PUT=do_POST;do_DELETE=do_POST;do_PATCH=do_POST
    return Handler


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--state',required=True,type=Path);parser.add_argument('--port',type=int,default=18896)
    args=parser.parse_args();state(args.state)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),handler(args.state))
    print(f'Synthetic-only source on 127.0.0.1:{args.port}; no portfolio or write routes',flush=True)
    try:server.serve_forever()
    finally:server.server_close()


if __name__=='__main__':main()
