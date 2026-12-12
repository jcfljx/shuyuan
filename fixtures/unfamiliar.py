"""原创陌生模板：不按 URL 类型命名，入口经书库再到详情/目录/章节。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

INTRO = '海边的少年捡到一枚古老罗盘，跟随星光出发，穿过群山与迷雾，寻找失落之城的往事。'
TEXT = '晚风从海面吹来，船舷边的灯火在暮色里轻轻摇晃。少年望着远处的群山，知道前方还有漫长的旅程。'


def unfamiliar_pages(root):
    pages = {
        root + '/': '<title>陌生书库</title><a href="/gateway">进入书库</a>',
        root + '/unknown': '<title>陌生书库</title><a href="/gateway">进入书库</a>',
        root + '/gateway': '<title>全部作品</title><a href="/read/fake1">暂未开放</a><a href="/read/fake2">无效作品</a>'
                           '<a href="/read/7">海上星图</a><a href="/chapter/8">山间来信</a>',
        root + '/read/fake1': '<h1>登录</h1>', root + '/read/fake2': '<h1>首页</h1>',
    }
    for number, name, path in [(7, '海上星图', '/read/7'), (8, '山间来信', '/chapter/8')]:
        catalog = f'/switch?section={number}'
        pages[root + path] = f'<h1>{name}</h1><p>作者：林舟</p><div class="intro">简介：{INTRO}</div><a href="{catalog}">作品章节</a>'
        pages[root + catalog] = f'<h1>{name}</h1><div class="stream">' + ''.join(
            f'<a href="/line?book={number}&amp;part={i}">第{i}章 海风{i}</a>' for i in range(1, 4)
        ) + f'</div><a href="{path}">书籍介绍</a>'
        for i in range(1, 4):
            pages[root + f'/line?book={number}&part={i}'] = (
                f'<h1>第{i}章 海风{i}</h1><div id="reading">' + ''.join(f'<p>{TEXT}这是航行的第{i}天。</p>' for _ in range(4))
                + f'</div><a href="{catalog}">返回目录</a><a href="{path}">书籍介绍</a><a href="/">首页</a>'
            )
    return pages


def make_unfamiliar_server(port=0, *, gated=False):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            root = f'http://127.0.0.1:{self.server.server_address[1]}'
            if gated and self.path.startswith('/line?'):
                self.send_response(302)
                self.send_header('Location', '/user/verify.html#' + self.path)
                self.end_headers()
                return
            if gated and self.path.startswith('/user/verify.html'):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write('<title>加载中……</title>加载中……<script>location.href="/userverify"+location.hash;</script>'.encode('utf-8'))
                return
            html = unfamiliar_pages(root).get(root + self.path)
            self.send_response(200 if html is not None else 404)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write((html or 'not found').encode('utf-8'))

        def log_message(self, *args):
            pass
    return ThreadingHTTPServer(('127.0.0.1', port), Handler)
