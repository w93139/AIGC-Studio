"""Loopback-only, same-origin HTTP. No network or plugin calls from editing endpoints."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from . import demo, model, directing, techniques, connector, methods, comparison, drafts, backup, handoff, selection, preparation, consult

WEB=Path(__file__).resolve().parents[1]/'web'
TYPES={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8',
       '.css':'text/css; charset=utf-8','.webp':'image/webp','.svg':'image/svg+xml'}
JSON='application/json; charset=utf-8'
FILES={'index.html','logo.svg','style.css','library.css','screening.css','studio.js','library.js','icons.js',
       'director.js','director.css','connection.js','methods.js','methods.css',
       'desk.js','desk.css','selection.js'}
BOARDS={f'shot{i}.webp':i for i in range(1,7)}

def scope(app):
    """Identify this exact installation, database file, source revision and snapshot mode."""
    root=WEB.parent
    entry=app.path.resolve(strict=True)
    stamp=entry.stat()
    code=hashlib.sha256()
    code.update(json.dumps([str(root),str(entry),stamp.st_dev,stamp.st_ino,app.live]).encode())
    package=root/'studio'
    for name in (root/'app.py',*sorted(package.glob('*.py')),package/'qijing_probe.mjs',
                 *(WEB/k for k in sorted(FILES))):
        if name.is_symlink() or not name.is_file():
            continue
        code.update(name.name.encode()+b'\0'+hashlib.sha256(name.read_bytes()).digest())
    return code.hexdigest()[:32]

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,result,code=200,mime=JSON,download=False):
        body=result if isinstance(result,bytes) else json.dumps(result,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Studio-Scope',self.server.scope)
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Content-Security-Policy',"default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; img-src 'self' blob:; media-src 'self' blob:")
        if download:
            self.send_header('Content-Disposition','attachment; filename="studio.backup.json"')
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        host='127.0.0.1:'+str(self.server.server_port)
        origin=self.headers.get('Origin')
        if self.headers.get('Host')!=host or (origin is not None and origin!='http://'+host):
            return False
        if self.headers.get('Sec-Fetch-Site','none') not in ('same-origin','none'):
            return False
        return self.command!='POST' or (origin=='http://'+host and self.headers.get('X-Studio')=='local'
                and self.headers.get_content_type()=='application/json')

    def handle_request(self):
        if not self.allowed():
            return self.send(dict(error='仅允许本机同源访问'),403)
        sent=self.headers.get('X-Studio-Scope')
        if ((sent is not None and sent!=self.server.scope) or
                (self.command=='POST' and self.headers.get('Sec-Fetch-Site')=='same-origin' and not sent)):
            return self.send(dict(error='工作台目录、模式或程序已更换。为避免写错数据，请保留输入后重载页面。'),409)
        url=urlsplit(self.path)
        app=self.server.studio
        if self.command=='POST' and url.path in ('/api/action','/api/plan','/api/breakdown','/api/comparison',
                                                 '/api/draft','/api/handoff','/api/selection','/api/prepare','/api/consult'):
            size=int(self.headers.get('Content-Length','0'))
            model.require(0<size<=2*1024*1024,'请求内容大小超出限制，请分集处理')
            msg=json.loads(self.rfile.read(size).decode(),object_pairs_hook=backup._unique_object)
            if url.path=='/api/prepare':
                return self.send(preparation.preview(app.editing_view(msg),msg))
            if url.path=='/api/consult':
                return self.send(consult.preview(app.editing_view(msg),msg))
            if url.path=='/api/selection':
                return self.send(selection.preview(app.editing_view(msg),msg))
            if url.path=='/api/handoff':
                return self.send(handoff.preview(app.editing_view(msg),msg))
            if url.path=='/api/draft':
                return self.send(drafts.manage(app,msg))
            if url.path=='/api/comparison':
                return self.send(comparison.preview(app.editing_view(msg),msg))
            if url.path=='/api/plan':
                return self.send(directing.preview(app.editing_view(msg),msg))
            if url.path=='/api/breakdown':
                return self.send(directing.import_preview(app.editing_view(msg),msg))
            model.require(isinstance(msg,dict) and isinstance(msg.get('action'),str))
            action=msg['action']
            return self.send(app.change(action,msg.get('payload',{})),download=action=='export')
        if self.command=='GET':
            if url.path=='/api/health':
                return self.send({'app':'aigc-studio','schema':1,'scope':self.server.scope})
            if url.path=='/api/state':
                return self.send(model.overview(app.view()))
            if url.path=='/api/connector':
                return self.send(connector.inspect(live=app.live))
            if url.path=='/api/methods':
                return self.send(methods.search({k:v[0] for k,v in parse_qs(url.query).items()}))
            if url.path=='/api/techniques':
                return self.send(techniques.search({k:v[0] for k,v in parse_qs(url.query).items()}))
            if url.path=='/api/context':
                return self.send(model.context(app.view(),{k:v[0] for k,v in parse_qs(url.query).items()}))
            name='index.html' if url.path=='/' else url.path.lstrip('/')
            if name in FILES or name in BOARDS:
                path=WEB/name
                if not path.is_symlink() and path.is_file():
                    return self.send(path.read_bytes(), mime=TYPES[path.suffix])
                if name in BOARDS:
                    # Preserve historical URLs. Source-only copies render the demo locally.
                    return self.send(demo.storyboard(BOARDS[name]), mime=TYPES['.svg'])
        self.send(dict(error='无此地址'),404)

    def do_GET(self):
        try:
            self.handle_request()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (json.JSONDecodeError, UnicodeError,TypeError,RecursionError,OverflowError):
            self.send(dict(error='数据格式有误'),400)
        except ValueError as exc:
            self.send(dict(error=str(exc)[:120]),400)
        except Exception:
            self.send(dict(error='读取或保存失败，请检查本地数据目录'),500)

    do_POST=do_GET

def server(port, app):
    srv=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    srv.studio=app
    srv.scope=scope(app)
    return srv
