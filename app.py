#!/usr/bin/env python3
"""AIGC Studio — local UI and explicit, narrow Codex tool contract."""
from pathlib import Path
import argparse, json, os, sys, sqlite3, webbrowser, http.client
from studio import model,backup
from studio.db import Workspace,validate_restore
from studio.server import server

ROOT=Path(__file__).resolve().parent
TOOLS=['projects','context','search_docs','catalog','feedback','nominate','memory','experiment',
       'project_create','episode_add','shot_add','job_add']

def call(app,tool,x):
    model.require(isinstance(x,dict))
    if tool=='catalog':
        return model.CATALOG
    if tool=='projects':
        v=app.view()
        return dict(snapshot=v['snapshot'],projects=[{k:p[k] for k in ('id','title','source','mode','readonly','updated')}
                                                    for p in v['projects']])
    if tool=='context':
        return model.context(app.view(),x)
    if tool=='search_docs':
        words=model.string(x,'query',100,True).casefold().split()
        return [dict(id=d['id'],kind=d['kind'],title=d['title'],source=d['source'],**d['versions'][-1])
                for d in app.view()['docs'] if all(w in (d['title']+d['source']+d['versions'][-1]['body']).casefold() for w in words)]
    model.require(tool in TOOLS,'不支持此工具')
    return app.change(tool,x,'Codex')

def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description='AIGC Studio · 本机导演工作台')
    parser.add_argument('--data',type=Path, default=ROOT/'data',help='工作台私有目录')
    parser.add_argument('--offline',action='store_true',help='连本机奇镜快照也不读')
    sub=parser.add_subparsers(dest='command',required=True)
    run=sub.add_parser('serve')
    run.add_argument('--port',type=int,default=17836)
    run.add_argument('--open',action='store_true')
    api=sub.add_parser('call')
    api.add_argument('tool',choices=TOOLS)
    api.add_argument('payload',nargs='?',default='{}',help='JSON 对象，或 - 从标准输入读取')
    sub.add_parser('export').add_argument('file',type=Path)
    restore=sub.add_parser('restore')
    restore.add_argument('file',type=Path)
    restore.add_argument('empty',type=Path,help='新目录或空目录')
    args=parser.parse_args()
    if args.command=='restore':
        blob=args.file.read_bytes()
        validate_restore(blob)
        print(backup.restore(blob,args.empty))
        return
    app=Workspace(args.data,not args.offline)
    if args.command=='call':
        x=json.loads(sys.stdin.read() if args.payload=='-' else args.payload)
        print(json.dumps(call(app,args.tool,x),ensure_ascii=False,indent=2))
    elif args.command=='export':
        model.require(not args.file.exists(),'文件已存在，请使用新名称')
        blob=app.change('export',{},'本机命令')
        with args.file.open('xb') as f: f.write(blob)
        print(args.file.resolve())
    else:
        try:
            srv=server(args.port,app)
        except OSError:
            if args.open:
                c=http.client.HTTPConnection('127.0.0.1',args.port,timeout=2)
                try:
                    c.request('GET','/api/health')
                    if json.loads(c.getresponse().read(1024)).get('app')=='aigc-studio':
                        webbrowser.open(f'http://127.0.0.1:{args.port}/')
                        return
                except (OSError,http.client.HTTPException,ValueError,AttributeError):
                    pass
                finally: c.close()
            raise ValueError('本机端口被占用，请另选 --port。不会终止原进程。')
        with srv:
            url=f'http://127.0.0.1:{srv.server_port}/'
            print('工作台已就绪',url,'  按 Control+C 停止',flush=True)
            if args.open: webbrowser.open(url)
            try: srv.serve_forever()
            except KeyboardInterrupt: pass

if __name__=='__main__':
    try:
        main()
    except (ValueError,OSError,sqlite3.Error) as exc:
        sys.exit('未完成 · '+str(exc))
