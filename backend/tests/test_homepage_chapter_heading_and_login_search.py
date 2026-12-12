"""回归测试：h3 章节标题+页脚标签云不误杀正文、根首页不误判详情/目录、低信噪比标签云不作目录、搜索跳登录页准确识别、失败原因写入日志流。"""

from __future__ import annotations

import asyncio

from app.analyzer.body_quality import page_listing_reason
from app.analyzer.content import extract_content
from app.analyzer.discovery import inspect_page
from app.analyzer.page import Page
from app.analyzer.search import discover_search
from app.analyzer.toc import extract_toc
from app.crawler.http_client import FetchResult
from app.services.task_manager import TaskManager


def _chapter_with_h3_and_tag_cloud() -> str:
    tag_links = "".join(
        f'<a href="/tag/{i}.html">热门小说推荐词{i}</a>' for i in range(1, 60)
    )
    paras = "".join(
        f"<p>这是第{i}段清晰完整的章节正文内容，描写主角在归墟海夜航船上观察罗盘变化与潮汐律动的细节。</p>"
        for i in range(1, 16)
    )
    return f"""<!DOCTYPE html>
<html>
<head><title>第506章 大结局_测试小说_紫夜站</title></head>
<body>
  <header><h1 class="logo"><a href="/">笔趣阁</a></h1></header>
  <div class="word_read">
    <h3>第506章 大结局（第1页）</h3>
    <div class="read_btn"><a href="/book/1/505.html">上一章</a><a href="/book/1/">目录</a><a href="/book/1/507.html">下一章</a></div>
    {paras}
  </div>
  <div class="layout layout3">
    <h2>最新标签</h2>
    <ul class="txt-list">{tag_links}</ul>
  </div>
</body>
</html>"""


def test_h3_chapter_with_footer_tag_cloud_not_rejected() -> None:
    page = Page(_chapter_with_h3_and_tag_cloud(), "https://example.test/book/1/506.html")
    assert page_listing_reason(page) == ""
    content = extract_content(page)
    assert content.ok is True
    assert "word_read" in content.selector
    assert content.char_count >= 200


def test_root_homepage_not_selected_as_book_detail_or_toc() -> None:
    chapter_links = "".join(
        f'<li><a href="/book/{i}/100.html">第{i}章 最新章节</a></li>' for i in range(1, 16)
    )
    html = f"""<!DOCTYPE html>
<html>
<head><title>紫夜小说_免费小说网</title><meta name="description" content="紫夜小说网提供热门免费小说在线阅读和最新章节更新。"></head>
<body>
  <h2>经典推荐</h2>
  <div class="intro">本站所有小说为转载作品，所有章节均由网友上传，转载至本站只是为了宣传本书让更多读者欣赏。</div>
  <div class="image"><img src="/img/1.jpg" /></div>
  <ul class="latest">{chapter_links}</ul>
</body>
</html>"""
    url = "https://example.test/"
    page = Page(html, url)
    res = FetchResult(url=url, final_url=url, status=200, text=html)
    ev = inspect_page(page, res)
    assert "book_detail" not in ev.roles
    assert "toc" not in ev.roles
    assert ev.detail_score == 0


def test_low_snr_tag_cloud_not_accepted_as_toc() -> None:
    # 50 个链接里只有 4 个碰巧含“第X章”，有效率 8% < 30%，不能当成章节目录
    links = [f'<a href="/tag/k{i}.html">都市热血推荐词{i}</a>' for i in range(46)]
    links += [f'<a href="/biquge/{i}.html">第{i}章 番外篇</a>' for i in range(1, 5)]
    html = f"""<!DOCTYPE html>
<html><head><title>标签页</title></head>
<body><div class="layout3"><ul class="txt-list">{''.join(links)}</ul></div></body></html>"""
    page = Page(html, "https://example.test/tags/")
    toc = extract_toc(page)
    assert toc.ok is False


def test_search_redirect_to_login_reported_accurately() -> None:
    home_html = """<!DOCTYPE html><html><head><title>测试站</title></head><body>
      <form action="/search.html" method="post"><input name="s" type="text"/><button type="submit">搜索</button></form>
    </body></html>"""
    login_html = """<!DOCTYPE html><html><head><title>用户登录_测试站</title></head><body>
      <h1>请先登录</h1>
      <form action="/login.html" method="post"><input name="u"/><input type="password" name="p"/></form>
    </body></html>"""

    class FakeFetcher:
        async def fetch(self, url, **kwargs):
            return FetchResult(
                url=url,
                final_url="https://example.test/login.html",
                status=200,
                text=login_html,
            )

    home = Page(home_html, "https://example.test/")
    result = asyncio.run(discover_search(FakeFetcher(), home, test_keywords=["凡人"]))
    assert result.supported is False
    assert "需要登录" in result.analysis.error


def test_task_manager_logs_error_line_on_failure() -> None:
    from app.models.schemas import GenerateOptions

    async def run_case():
        tm = TaskManager()
        ctx = tm.create("https://example.test/", GenerateOptions())

        async def boom():
            raise RuntimeError("HTTP 403：网站拒绝访问当前请求")

        tm.start(ctx, boom)
        await ctx.task
        return ctx.state

    state = asyncio.run(run_case())
    assert state.status == "failed"
    assert any(log.level == "error" and "HTTP 403" in log.message for log in state.logs)
