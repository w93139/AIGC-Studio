"""Loopback-only, same-origin HTTP. No network or plugin calls from editing endpoints."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from . import demo, model

WEB=Path(__file__).resolve().parents[1]/'web'
TYPES={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8',
       '.css':'text/css; charset=utf-8','.webp':'image/webp','.svg':'image/svg+xml'}
JSON='application/json; charset=utf-8'
FILES={'index.html','logo.svg','style.css','library.css','screening.css','studio.js','library.js','icons.js'}
BOARDS={f'shot{i}.webp':i for i in range(1,7)}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,result,code=200,mime=JSON,download=False):
        body=result if isinstance(result,bytes) else json.dumps(result,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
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
        url=urlsplit(self.path)
        app=self.server.studio
        if self.command=='POST' and url.path=='/api/action':
            size=int(self.headers.get('Content-Length','0'))
            model.require(0<size<=256*1024,'请求内容大小超出限制')
            msg=json.loads(self.rfile.read(size).decode())
            model.require(isinstance(msg,dict) and isinstance(msg.get('action'),str))
            action=msg['action']
            return self.send(app.change(action,msg.get('payload',{})),download=action=='export')
        if self.command=='GET':
            if url.path=='/api/health':
                return self.send({'app':'aigc-studio','schema':1})
            if url.path=='/api/state':
                return self.send(app.view())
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
    return srv
