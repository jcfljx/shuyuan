"""原创变体测试站：布局、标题及失效入口独立组合，不访问外部网站。"""
from urllib.parse import urlsplit

ROOT = 'https://robust.example'
LAYOUTS = ('ul', 'dl', 'links', 'table')
FAULTS = ('clean', 'first_three_missing', 'mixed_rows', 'decoy_group', 'wrong_first_title', 'deep_entry', 'first_six_missing', 'all_missing')
TITLES = ('numbered', 'single', 'plain')
TEXT = '晨光照亮安静的海港，少年展开地图，与伙伴乘船出发，寻找群山之间失落的城池。' * 12
INTRO = '一段关于海上旅行与山间来信的故事，旅人凭借古老的地图，寻找远方失落的城池。'


def title(number, mode):
    if mode == 'single':
        return '一二三四五六七八'[number - 1]
    return f'第{number}章 海港' if mode == 'numbered' else f'海港{number}'


def catalog(layout, entries, extra=''):
    if layout == 'links':
        return '<div class="catalog">' + entries + extra + '</div>'
    tag, item = {'ul': ('ul', 'li'), 'dl': ('dl', 'dd'), 'table': ('table', 'tr')}[layout]
    return f'<{tag} class="catalog">' + entries + extra + f'</{tag}>'


def row(layout, anchor, cls=''):
    if layout == 'links':
        return anchor.replace('<a ', f'<a class="{cls}" ', 1)
    tag = {'ul': 'li', 'dl': 'dd', 'table': 'tr'}[layout]
    inside = f'<td>{anchor}</td>' if layout == 'table' else anchor
    return f'<{tag} class="{cls}">{inside}</{tag}>'


def pages_for(layout='ul', fault='clean', mode='numbered'):
    pages = {}
    entry = ROOT + '/'
    home = '<title>海港书库</title><form action="/s"><input name="q"></form>'
    search = '<div class="results">'
    for book in (1, 2):
        name = '海上星图' if book == 1 else '山间来信'
        book_url = ROOT + f'/book/{book}/'
        link = f'<a href="{book_url}">{name}</a>'
        home += link
        search += '<div class="book"><h3>' + link + '</h3><p>作者：林舟</p><p>分类：幻想小说</p></div>'
        entries = ''.join(row(layout, f'<a href="/{book}/{100 + chapter}.html">{title(chapter, mode)}</a>') for chapter in range(1, 9))
        extra = row(layout, '<a href="/category">下一页</a>', 'pager') + row(layout, '广告位置', 'advert') if fault == 'mixed_rows' else ''
        decoy = '<ul class="chapter-list">' + ''.join(
            '<li><a href="/99/100.html">第99章 旧链接</a></li>' for _ in range(3)) + ''.join('<li>暂停更新</li>' for _ in range(30)) + '</ul>' if fault == 'decoy_group' else ''
        pages[book_url] = f'<h1>{name}</h1><p>作者：林舟</p><div class="intro">简介：{INTRO}</div>' + decoy + catalog(layout, entries, extra)
        for chapter in range(1, 9):
            missing = (fault == 'first_three_missing' and chapter <= 3) or (fault == 'first_six_missing' and chapter <= 6) or fault == 'all_missing'
            if missing:
                continue
            heading = '无关作品的章节' if fault == 'wrong_first_title' and chapter == 1 else title(chapter, mode)
            pages[ROOT + f'/{book}/{100 + chapter}.html'] = f'<header><h1>{name}</h1></header><section><h1>{heading}</h1><div id="reading">{TEXT}</div></section><a href="{book_url}">返回目录</a>'
    if fault == 'deep_entry':
        pages[entry] = '<title>海港书库</title><a href="/gate/a">进入书库</a>'
        pages[ROOT + '/gate/a'] = '<a href="/gate/b">全部作品</a>'
        pages[ROOT + '/gate/b'] = '<a href="/gate/c">作品列表</a>'
        pages[ROOT + '/gate/c'] = home
    else:
        pages[entry] = home
    pages[ROOT + '/s'] = search + '</div>'
    return pages


class MatrixFetcher:
    def __init__(self, pages):
        self.pages, self.calls, self.request_count = pages, [], 0

    async def fetch(self, url, **kwargs):
        from app.crawler.http_client import FetchResult
        from app.crawler.url_options import split_url_options
        original = url
        url, _ = split_url_options(url)
        self.calls.append(url)
        self.request_count += 1
        lookup = ROOT + '/s' if urlsplit(url).path == '/s' else url
        html = self.pages.get(lookup)
        return FetchResult(url=original, final_url=url, status=200 if html else 404,
            text=html or '', error='' if html else 'not found')


def make_robustness_server(port=0, *, reload_once=False):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            root = f'http://127.0.0.1:{self.server.server_address[1]}'
            if reload_once and self.path == '/' and 'normal_session=ready' not in self.headers.get('Cookie',''):
                self.send_response(403)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Set-Cookie','normal_session=ready; Path=/')
                self.end_headers()
                self.wfile.write(b'<html><title></title></html><script>window.location.href="/";</script>')
                return
            pages = pages_for('table', 'first_six_missing', 'single')
            key = ROOT + ('/s' if urlsplit(self.path).path == '/s' else self.path)
            html = pages.get(key)
            if html is not None:
                if '/book/' in key:
                    html = html.replace('</table>', row('table', '<a href="/category">下一页</a>', 'pager')
                                        + row('table', '广告位置', 'advert') + '</table>')
                html = html.replace(ROOT, root)
            self.send_response(200 if html is not None else 404)
            self.send_header('Content-Type','text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write((html or 'not found').encode('utf-8'))
        def log_message(self, *args):
            pass
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)
