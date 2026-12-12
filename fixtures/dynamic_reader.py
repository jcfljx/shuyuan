"""原创动态阅读站：同源目录，章节经普通 JS/HTTP 跳转到跨站 hash 路由。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TITLES = ['第一章 海港', '第二章 启航', '第三章 归来']
TEXT = '夜色降临，海风吹过船舷。少年收好罗盘，和同伴商量明日的航程，决定越过群山去寻找古城。'


def make_dynamic_servers(*, with_search=False):
    class Reader(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.read_requests += 1
            if with_search and self.path.startswith('/api/search?'):
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({'data': [{'id': i, 'title': name, 'author': '林舟'}
                    for i, name in [(27, '海港来信'), (28, '海港旧事')]]}, ensure_ascii=False).encode('utf-8'))
                return
            if with_search and self.path.startswith('/js/reader.js'):
                self.send_response(200)
                self.send_header('Content-Type', 'application/javascript; charset=utf-8')
                self.end_headers()
                self.wfile.write(b'''function url_book(id){return '/#/book/'+id+'/';} const searchApi='/api/search?q=';''')
                return
            script = '''<title>云间阅读</title><div id="app"></div><script>
const titles=TITLE_VALUES;const body=BODY_VALUE;
const part=Number((location.hash.match(/(\d+)\.html$/)||[])[1]||1);
if(/\\d+\\.html$/.test(location.hash)){setTimeout(()=>{document.getElementById('app').innerHTML='<h1>'+titles[part-1]+'</h1><div id="chaptercontent"><p>'+body+'</p><p>'+body+'</p></div>';},80);}
</script>'''.replace('TITLE_VALUES', json.dumps(TITLES)).replace('BODY_VALUE', json.dumps(TEXT * 5))
            if with_search:
                script = script.replace('<div id="app">', '<script src="/js/reader.js"></script><div id="app">')
                extra = '''<script>
if(!/\\d+\\.html$/.test(location.hash)){
  const id=Number((location.hash.match(/book\\/(\\d+)/)||[])[1]||27);
  const name=id===27?'海港来信':'海港旧事';
  setTimeout(()=>{document.getElementById('app').innerHTML='<h1 id="title">'+name+'</h1><p id="author">作者：林舟</p><div class="intro">简介：一位来自港口的信使，带着没有署名的信出发，寻找曾经失散的友人，意外卷入群山中的旧事。</div><div class="toc">'+['第一章 海港','第二章 启航','第三章 归来'].map((t,i)=>'<a href="/#/book/'+id+'/'+(i+1)+'.html">'+t+'</a>').join('')+'</div>';},160);
}
</script>'''
                script += extra
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(script.encode('utf-8'))

        def log_message(self, *args):
            pass

    reader = ThreadingHTTPServer(('127.0.0.1', 0), Reader)
    reader.read_requests = 0
    reader_root = f'http://127.0.0.1:{reader.server_address[1]}'

    class Source(BaseHTTPRequestHandler):
        def do_GET(self):
            if with_search and self.path.startswith('/js/search.js'):
                self.send_response(200)
                self.send_header('Content-Type', 'application/javascript; charset=utf-8')
                self.end_headers()
                self.wfile.write(b'''const notice='captcha login';const form='<form action="/s"><input name="q" type="search"></form>';''')
                return
            if with_search and self.path.startswith('/s?'):
                self.send_response(302)
                self.send_header('Location', reader_root + '/#/search?q=hello')
                self.end_headers()
                return
            if self.path.startswith('/chapter/'):
                part = self.path.rsplit('/', 1)[1]
                self.send_response(302)
                self.send_header('Location', '/user/verify.html#' + part)
                self.end_headers()
                return
            if self.path.startswith('/user/verify.html'):
                html = '<title>加载中</title>加载中<script>location.href=' + json.dumps(reader_root + '/#/book/27/') + '+location.hash.slice(1)+".html";</script>'
            elif self.path == '/':
                html = '<title>云间书库</title><a href="/book/13/">海港来信</a>'
                if with_search:
                    html += '<script src="/js/search.js"></script>'
            elif self.path == '/book/13/':
                html = '<h1>海港来信</h1><p>作者：林舟</p><div class="intro">简介：一位来自港口的信使，带着没有署名的信出发，寻找曾经失散的友人，意外卷入群山中的旧事。</div><div class="toc">' + ''.join(
                    f'<a href="/chapter/{i}">{title}</a>' for i, title in enumerate(TITLES, 1)) + '</div>'
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(html.encode('utf-8'))

        def log_message(self, *args):
            pass

    source = ThreadingHTTPServer(('127.0.0.1', 0), Source)
    return source, reader


def start_dynamic_servers(*, with_search=False):
    servers = make_dynamic_servers(with_search=with_search)
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return servers
