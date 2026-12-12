"""11 个异构站型 + 2 个负向对照（共 13 个全合成虚构站点，零联网、无真实版权文本）。"""

from __future__ import annotations

import json
from urllib.parse import quote_plus

from fixtures.golden_corpus.har_sites import build_har_xhr_json_site
from fixtures.golden_corpus.models import (
    FC_AUTHOR_MISSING,
    FC_CONTENT_HAS_AD_NOISE,
    FC_CONTENT_HAS_HIDDEN_NOISE,
    FC_NAME_CONSTANT_ACROSS_BOOKS,
    FC_NAME_MISMATCH,
    FC_NAME_MISMATCH_SITE_NAME,
    FC_NEXT_CONTENT_MISFIRE,
    FC_SEARCH_302_UNHANDLED,
    FC_VERIFICATION_FAILED,
    GoldenSite,
    GroundTruth,
    MockRoute,
)

# ---------------------------------------------------------------------------
# 全合成原创段落素材（避免引入任何真实作品文本）
# ---------------------------------------------------------------------------

_CH1_PARAS = [
    "归墟海的潮水在子夜时分缓缓退去，露出礁石上被海盐侵蚀的古旧刻度。林墨蹲下身，用手电照亮那枚嵌在石缝里的黄铜罗盘。",
    "罗盘表盘已经生出淡淡铜绿，唯有中央的银针仍在微微颤动，稳稳指向东南方向的暗礁群。风从海面吹来，带着淡淡的铁锈气息。",
    "他合上随身携带的航海笔记，把最后一行观测记录圈出来。半个月前在旧书肆买下的残页，此刻终于与眼前的地形严丝合缝地对上了。",
    "远处的渔火在薄雾里明灭不定，潮声拍打着堤岸，像是在催促旅人趁着天色未亮踏上航程。",
]

_CH2_PARAS = [
    "黎明前的薄雾笼罩着整座浅湾，木船顺着退潮形成的暗流悄然滑出港口。船头的油灯在海风里摇晃，将甲板照得忽明忽暗。",
    "林墨对照着星图核对航向，每隔一刻钟便在石板上记下水深与风速。罗盘指针不再剧烈摆动，而是安静地贴着东南刻度前行。",
    "随着阳光穿透云层，海面浮现出一排隐约可见的石柱遗迹，宛如沉睡千年的水下长廊在晨光中苏醒。",
    "船尾的水手收紧帆索，轻声提醒前方水势渐急，必须赶在正午涨潮前穿过那道狭窄的石门。",
]

_CH3_PARAS = [
    "正午将近，木船稳稳停靠在石柱环抱的静水湾内。岸边石阶由整块青灰岩凿成，虽历尽风霜却依旧平整。",
    "拾级而上，一座半埋在沙砾里的圆顶观测厅出现在视野尽头。拱门上方刻着细密的星轨纹路，与笔记扉页的图腾如出一辙。",
    "推开沉重的石门，厅内并无想象中的潮湿霉味，空气干燥清凉，正中的石台上整齐摆放着三卷封存完好的青铜星册。",
    "林墨轻轻拂去封泥上的细沙，意识到关于归墟古航道的真正秘密，此刻才刚刚揭开序幕。",
]

_BOOK2_CH1_PARAS = [
    "秋雨敲打着青瓦屋檐，书铺后院的竹影在窗纸上轻轻摇曳。苏晚晴点亮案头油灯，展开一卷刚从北城旧阁收回的山水舆图。",
    "舆图边角用朱砂标注着几处早已废弃的古驿站，墨迹虽淡，却依然能辨认出当年测绘匠人严谨的笔法。",
    "她翻开手边的县志逐一核对地名，发现其中一座名为白鹭渡的渡口，在百年前某次改道后便从官方文书里彻底消失了。",
    "檐下雨声渐密，灯芯轻轻爆开一朵灯花，案上的茶水早已凉透，而她的思绪却越发清明。",
]

_BOOK2_CH2_PARAS = [
    "次日雨霁，山间升起乳白色的晨岚。苏晚晴背着装有拓印纸与炭笔的布囊，沿着青石板小路向城北山谷走去。",
    "溪水涨了半尺，清澈见底，石桥尽头立着一块半截入土的界碑，上面模糊刻着白鹭二字与早已磨平的年号。",
    "顺着界碑所指的方向穿过竹林，几间坍塌大半的砖木旧屋静静伏在坡地上，门楣上的石雕仍保持着飞鸟展翅的姿态。",
    "她在石阶前停住脚步，取出随身尺规记录下方位角度，准备回城后重新绘制完整的古驿路线图。",
]


def _route(body: str, *, status: int = 200, encoding: str = "utf-8", location: str = "") -> MockRoute:
    return MockRoute(
        body=body,
        status=status,
        content_type=f"text/html; charset={encoding}",
        encoding=encoding,
        location=location,
    )


def _paras_html(paras: list[str]) -> str:
    return "\n".join(f"<p>{p}</p>" for p in paras)


# ---------------------------------------------------------------------------
# 1. P0 门禁：标准静态小说站
# ---------------------------------------------------------------------------
def _site_standard_static() -> GoldenSite:
    root = "https://static-std.golden.test"
    home = f"""<!doctype html>
    <html><head><meta charset="utf-8"><title>清风书阁</title></head>
    <body>
      <header class="site-header"><a href="/">清风书阁</a>
        <form action="/search" method="get"><input name="q" placeholder="搜索书名"><button>搜索</button></form>
      </header>
      <main class="hot-books">
        <div class="book-item"><a href="/book/101/">星海拾遗</a><span>作者：林墨</span></div>
        <div class="book-item"><a href="/book/102/">白鹭旧闻</a><span>作者：苏晚晴</span></div>
      </main>
    </body></html>"""
    search_page = f"""<!doctype html>
    <html><head><meta charset="utf-8"><title>搜索结果 - 清风书阁</title></head>
    <body>
      <div class="search-list">
        <div class="result-item">
          <h3><a href="/book/101/">星海拾遗</a></h3>
          <p>作者：林墨</p><p>分类：奇幻</p>
          <p class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</p>
        </div>
        <div class="result-item">
          <h3><a href="/book/102/">白鹭旧闻</a></h3>
          <p>作者：苏晚晴</p><p>分类：历史</p>
          <p class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</p>
        </div>
      </div>
    </body></html>"""
    detail1 = f"""<!doctype html>
    <html><head><meta charset="utf-8"><title>星海拾遗_清风书阁</title></head>
    <body>
      <div class="book-detail">
        <img class="book-cover" src="/covers/101.jpg" alt="星海拾遗" width="140" />
        <h1>星海拾遗</h1>
        <p>作者：林墨</p>
        <p>分类：奇幻</p>
        <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div>
      </div>
      <div class="listmain"><dl>
        <dd><a href="/book/101/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/101/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/101/3.html">第三章 静水观测厅</a></dd>
      </dl></div>
    </body></html>"""
    detail2 = f"""<!doctype html>
    <html><head><meta charset="utf-8"><title>白鹭旧闻_清风书阁</title></head>
    <body>
      <div class="book-detail">
        <img class="book-cover" src="/covers/102.jpg" alt="白鹭旧闻" width="140" />
        <h1>白鹭旧闻</h1>
        <p>作者：苏晚晴</p>
        <p>分类：历史</p>
        <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div>
      </div>
      <div class="listmain"><dl>
        <dd><a href="/book/102/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/102/2.html">第二章 溪畔界碑</a></dd>
      </dl></div>
    </body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html>
        <html><head><meta charset="utf-8"><title>{title}_清风书阁</title></head>
        <body>
          <article class="reader"><h1>{title}</h1><div id="content">{_paras_html(paras)}</div>
          <div class="pager"><a href="{back}">返回目录</a></div></article>
        </body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"GET {root}/search?*": _route(search_page),
        f"{root}/book/101/": _route(detail1),
        f"{root}/book/102/": _route(detail2),
        f"{root}/book/101/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/101/")),
        f"{root}/book/101/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/101/")),
        f"{root}/book/101/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/101/")),
        f"{root}/book/102/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/102/")),
        f"{root}/book/102/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/102/")),
    }
    return GoldenSite(
        site_id="standard_static_novel",
        title="标准静态小说站（正向门禁基准）",
        entry_url=f"{root}/",
        target_phase="P0",
        expected_verified=True,
        known_failure_codes=[],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            cover_contains="/covers/101.jpg",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘", "航海笔记"],
            content_forbidden=[],
            min_content_chars=200,
            expect_search_supported=True,
        ),
    )


# ---------------------------------------------------------------------------
# 2. P0 门禁：GBK 表格搜索 + 极简无 class 详情页
# ---------------------------------------------------------------------------
def _site_table_gbk() -> GoldenSite:
    root = "https://gbk-table.golden.test"
    home = f"""<!doctype html>
    <html><head><meta charset="gbk"><title>青石文库</title></head>
    <body>
      <form action="/modules/article/search.php" method="get" accept-charset="gbk">
        <input type="text" name="searchkey" placeholder="搜索小说" /><button type="submit">搜索</button>
      </form>
      <div><a href="/book/201/">星海拾遗</a><a href="/book/202/">白鹭旧闻</a></div>
    </body></html>"""
    search_table = """<!doctype html>
    <html><head><meta charset="gbk"><title>搜索结果</title></head>
    <body>
      <table class="grid">
        <tr><th>文章名称</th><th>最新章节</th><th>作者</th><th>状态</th></tr>
        <tr><td><a href="/book/201/">星海拾遗</a></td><td><a href="/book/201/3.html">第三章 静水观测厅</a></td><td>林墨</td><td>连载</td></tr>
        <tr><td><a href="/book/202/">白鹭旧闻</a></td><td><a href="/book/202/2.html">第二章 溪畔界碑</a></td><td>苏晚晴</td><td>完结</td></tr>
      </table>
    </body></html>"""
    detail1 = """<!doctype html>
    <html><head><meta charset="gbk"><title>星海拾遗_青石文库</title></head>
    <body>
      <div>
        <h1>星海拾遗</h1>
        <p>作者：林墨</p>
        <p>分类：玄幻</p>
        <p>简介：归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</p>
      </div>
      <ul>
        <li><a href="/book/201/1.html">第一章 归墟之始</a></li>
        <li><a href="/book/201/2.html">第二章 浅湾出航</a></li>
        <li><a href="/book/201/3.html">第三章 静水观测厅</a></li>
      </ul>
    </body></html>"""
    detail2 = """<!doctype html>
    <html><head><meta charset="gbk"><title>白鹭旧闻_青石文库</title></head>
    <body>
      <div>
        <h1>白鹭旧闻</h1>
        <p>作者：苏晚晴</p>
        <p>分类：历史</p>
        <p>简介：由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</p>
      </div>
      <ul>
        <li><a href="/book/202/1.html">第一章 秋雨舆图</a></li>
        <li><a href="/book/202/2.html">第二章 溪畔界碑</a></li>
      </ul>
    </body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html>
        <html><head><meta charset="gbk"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="txt">{_paras_html(paras)}</div><a href="{back}">目录</a></body></html>"""

    routes = {
        f"{root}/": _route(home, encoding="gbk"),
        f"GET {root}/modules/article/search.php?*": _route(search_table, encoding="gbk"),
        f"{root}/book/201/": _route(detail1, encoding="gbk"),
        f"{root}/book/202/": _route(detail2, encoding="gbk"),
        f"{root}/book/201/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/201/"), encoding="gbk"),
        f"{root}/book/201/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/201/"), encoding="gbk"),
        f"{root}/book/201/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/201/"), encoding="gbk"),
        f"{root}/book/202/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/202/"), encoding="gbk"),
        f"{root}/book/202/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/202/"), encoding="gbk"),
    }
    return GoldenSite(
        site_id="table_gbk_search",
        title="GBK 编码表格搜索 + 无 class 极简页",
        entry_url=f"{root}/",
        target_phase="P0",
        expected_verified=True,
        known_failure_codes=[],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=200,
            expect_search_supported=True,
        ),
    )


# ---------------------------------------------------------------------------
# 3. P0 门禁：空搜索页含页头导航（巩固防导航误判）
# ---------------------------------------------------------------------------
def _site_search_header_nav_empty() -> GoldenSite:
    root = "https://nav-search.golden.test"
    header = """<div class="header"><div class="nav"><ul>
      <li><a href="/">首页</a></li><li><a href="/xuanhuan/">玄幻</a></li>
      <li><a href="/xiuzhen/">修真</a></li><li><a href="/dushi/">都市</a></li>
      <li><a href="/kehuan/">科幻</a></li><li><a href="/lishi/">历史</a></li>
    </ul></div></div>"""
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>晨星小说</title></head>
    <body>{header}
      <form action="/s" method="get"><input name="q" placeholder="搜索书名"><button>搜索</button></form>
      <div class="hot"><div class="item"><a href="/book/301/">星海拾遗</a><span>作者：林墨</span></div>
      <div class="item"><a href="/book/302/">白鹭旧闻</a><span>作者：苏晚晴</span></div></div>
    </body></html>"""
    empty_s = f"""<!doctype html><html><head><meta charset="utf-8"><title>搜索 - 晨星小说</title></head>
    <body>{header}<div class="so_list"><p>暂无匹配小说</p></div></body></html>"""
    detail1 = f"""<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗_晨星小说</title></head>
    <body>{header}<div class="book"><h1>星海拾遗</h1><p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/301/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/301/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/301/3.html">第三章 静水观测厅</a></dd>
      </dl></div></body></html>"""
    detail2 = f"""<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻_晨星小说</title></head>
    <body>{header}<div class="book"><h1>白鹭旧闻</h1><p>作者：苏晚晴</p>
      <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/302/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/302/2.html">第二章 溪畔界碑</a></dd>
      </dl></div></body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body>{header}<h1>{title}</h1><div id="content">{_paras_html(paras)}</div><a href="{back}">目录</a></body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"GET {root}/s?*": _route(empty_s),
        f"{root}/book/301/": _route(detail1),
        f"{root}/book/302/": _route(detail2),
        f"{root}/book/301/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/301/")),
        f"{root}/book/301/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/301/")),
        f"{root}/book/301/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/301/")),
        f"{root}/book/302/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/302/")),
        f"{root}/book/302/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/302/")),
    }
    return GoldenSite(
        site_id="search_header_nav_empty",
        title="空搜索结果页含页头导航（防误判门禁）",
        entry_url=f"{root}/",
        target_phase="P0",
        expected_verified=True,
        known_failure_codes=[],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=200,
            expect_search_supported=False,
        ),
    )


# ---------------------------------------------------------------------------
# 4. P0 门禁：分卷 + 分页目录合并 + 顶部最新章节剥离
# ---------------------------------------------------------------------------
def _site_volume_paginated_toc() -> GoldenSite:
    root = "https://vol-toc.golden.test"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>沧澜书院</title></head>
    <body>
      <div class="list"><a href="/book/401/">星海拾遗</a><a href="/book/402/">白鹭旧闻</a></div>
    </body></html>"""
    detail1 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗_沧澜书院</title></head>
    <body>
      <div class="info"><h1>星海拾遗</h1><p>作者：林墨</p>
        <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div>
        <a class="toc-link" href="/book/401/toc_1.html">章节目录</a>
      </div>
    </body></html>"""
    toc1_p1 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗目录_沧澜书院</title></head>
    <body>
      <h1>星海拾遗</h1>
      <div class="listmain"><dl>
        <dt>第一卷 归墟潮声</dt>
        <dd><a href="/book/401/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/401/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/401/3.html">第三章 静水观测厅</a></dd>
      </dl></div>
      <div class="toc-pager"><a class="next-page" href="/book/401/toc_2.html">下一页</a></div>
    </body></html>"""
    toc1_p2 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗目录第2页_沧澜书院</title></head>
    <body>
      <h1>星海拾遗</h1>
      <div class="listmain"><dl>
        <dt>第二卷 星轨长廊</dt>
        <dd><a href="/book/401/4.html">第四章 星册启封</a></dd>
        <dd><a href="/book/401/5.html">第五章 远海微光</a></dd>
        <dd><a href="/book/401/6.html">第六章 潮汐终章</a></dd>
      </dl></div>
      <div class="toc-pager"><a href="/book/401/toc_1.html">上一页</a></div>
    </body></html>"""
    detail2 = """<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻_沧澜书院</title></head>
    <body>
      <div class="info"><h1>白鹭旧闻</h1><p>作者：苏晚晴</p>
        <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div>
        <a class="toc-link" href="/book/402/toc_1.html">章节目录</a>
      </div>
    </body></html>"""
    toc2_p1 = """<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻目录</title></head>
    <body><h1>白鹭旧闻</h1><div class="listmain"><dl>
      <dt>第一卷 山城雨</dt>
      <dd><a href="/book/402/1.html">第一章 秋雨舆图</a></dd>
      <dd><a href="/book/402/2.html">第二章 溪畔界碑</a></dd>
      <dd><a href="/book/402/3.html">第三章 青瓦茶亭</a></dd>
    </dl></div></body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="content">{_paras_html(paras)}</div><a href="{back}">返回目录</a></body></html>"""

    ch4_paras = _CH3_PARAS + ["星册在微光下显露出一幅完整群岛星图，远方海平线正泛起微明。"]
    routes = {
        f"{root}/": _route(home),
        f"{root}/book/401/": _route(detail1),
        f"{root}/book/401/toc_1.html": _route(toc1_p1),
        f"{root}/book/401/toc_2.html": _route(toc1_p2),
        f"{root}/book/402/": _route(detail2),
        f"{root}/book/402/toc_1.html": _route(toc2_p1),
        f"{root}/book/401/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/401/toc_1.html")),
        f"{root}/book/401/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/401/toc_1.html")),
        f"{root}/book/401/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/401/toc_1.html")),
        f"{root}/book/401/4.html": _route(ch("第四章 星册启封", ch4_paras, "/book/401/toc_2.html")),
        f"{root}/book/401/5.html": _route(ch("第五章 远海微光", ch4_paras, "/book/401/toc_2.html")),
        f"{root}/book/401/6.html": _route(ch("第六章 潮汐终章", ch4_paras, "/book/401/toc_2.html")),
        f"{root}/book/402/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/402/toc_1.html")),
        f"{root}/book/402/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/402/toc_1.html")),
        f"{root}/book/402/3.html": _route(ch("第三章 青瓦茶亭", _BOOK2_CH2_PARAS, "/book/402/toc_1.html")),
    }
    return GoldenSite(
        site_id="volume_reverse_paginated_toc",
        title="分卷 + 全量分页目录合并",
        entry_url=f"{root}/",
        target_phase="P0",
        expected_verified=True,
        known_failure_codes=[],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            toc_first="第一章 归墟之始",
            toc_last="第六章 潮汐终章",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=200,
            expect_search_supported=False,
        ),
    )


# ---------------------------------------------------------------------------
# 5. P0 负向对照：同作者跨书（防止双书 Diff 误杀正确作者）
# ---------------------------------------------------------------------------
def _site_same_author_cross_book() -> GoldenSite:
    root = "https://same-author.golden.test"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>墨韵轩</title></head>
    <body>
      <div class="books">
        <a href="/book/501/">星海拾遗</a>
        <a href="/book/502/">白鹭旧闻</a>
      </div>
    </body></html>"""
    detail1 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗_墨韵轩</title></head>
    <body>
      <div class="book-info"><h1>星海拾遗</h1><p>作者：沈砚</p><p>分类：奇幻</p>
        <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/501/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/501/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/501/3.html">第三章 静水观测厅</a></dd>
      </dl></div>
    </body></html>"""
    detail2 = """<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻_墨韵轩</title></head>
    <body>
      <div class="book-info"><h1>白鹭旧闻</h1><p>作者：沈砚</p><p>分类：历史</p>
        <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/502/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/502/2.html">第二章 溪畔界碑</a></dd>
      </dl></div>
    </body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="content">{_paras_html(paras)}</div><a href="{back}">目录</a></body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"{root}/book/501/": _route(detail1),
        f"{root}/book/502/": _route(detail2),
        f"{root}/book/501/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/501/")),
        f"{root}/book/501/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/501/")),
        f"{root}/book/501/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/501/")),
        f"{root}/book/502/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/502/")),
        f"{root}/book/502/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/502/")),
    }
    return GoldenSite(
        site_id="same_author_cross_book",
        title="负向对照：双书同一作者（禁止误删 author）",
        entry_url=f"{root}/",
        target_phase="P0",
        expected_verified=True,
        known_failure_codes=[],
        is_negative_control=True,
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="沈砚",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=200,
        ),
    )


# ---------------------------------------------------------------------------
# 6. P0 负向对照：多章共现正常短对话（防止双章 Diff 误杀）
# ---------------------------------------------------------------------------
def _site_repeated_dialogue_content() -> GoldenSite:
    root = "https://dialogue-ctrl.golden.test"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>青灯书社</title></head>
    <body><div><a href="/book/601/">星海拾遗</a><a href="/book/602/">白鹭旧闻</a></div></body></html>"""
    detail1 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗_青灯书社</title></head>
    <body>
      <div class="info"><h1>星海拾遗</h1><p>作者：林墨</p>
        <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/601/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/601/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/601/3.html">第三章 静水观测厅</a></dd>
      </dl></div>
    </body></html>"""
    detail2 = """<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻_青灯书社</title></head>
    <body>
      <div class="info"><h1>白鹭旧闻</h1><p>作者：苏晚晴</p>
        <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/602/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/602/2.html">第二章 溪畔界碑</a></dd>
      </dl></div>
    </body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        mixed = ["嗯。", *paras[:2], "他知道。", *paras[2:]]
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="content">{_paras_html(mixed)}</div><a href="{back}">目录</a></body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"{root}/book/601/": _route(detail1),
        f"{root}/book/602/": _route(detail2),
        f"{root}/book/601/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/601/")),
        f"{root}/book/601/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/601/")),
        f"{root}/book/601/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/601/")),
        f"{root}/book/602/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/602/")),
        f"{root}/book/602/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/602/")),
    }
    return GoldenSite(
        site_id="repeated_dialogue_content",
        title="负向对照：多章共现短对话（禁止误删正常短句）",
        entry_url=f"{root}/",
        target_phase="P0",
        expected_verified=True,
        known_failure_codes=[],
        is_negative_control=True,
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["嗯。", "他知道。", "归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=200,
        ),
    )


# ---------------------------------------------------------------------------
# 7. P1 目标：页头 h1 为站名（复现奇书网问题）
# ---------------------------------------------------------------------------
def _site_h1_site_name() -> GoldenSite:
    root = "https://h1-site.golden.test"
    header = '<div class="top-bar"><h1 class="logo"><a href="/">云帆书屋</a></h1></div>'
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>云帆书屋</title></head>
    <body>{header}
      <div class="recommend">
        <div class="card"><a href="/book/701/">星海拾遗</a><span>作者：林墨</span></div>
        <div class="card"><a href="/book/702/">白鹭旧闻</a><span>作者：苏晚晴</span></div>
      </div>
    </body></html>"""
    detail1 = f"""<!doctype html><html><head><meta charset="utf-8">
      <title>星海拾遗_云帆书屋</title>
      <meta property="og:novel:book_name" content="星海拾遗" />
      <meta property="og:novel:author" content="林墨" />
      <meta property="og:novel:category" content="奇幻" />
      <meta property="og:image" content="{root}/covers/701.jpg" />
    </head><body>{header}
      <div class="detail-box">
        <h2 class="book-title">星海拾遗</h2>
        <p>作者：林墨</p>
        <p>分类：奇幻</p>
        <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div>
      </div>
      <div class="listmain"><dl>
        <dd><a href="/book/701/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/701/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/701/3.html">第三章 静水观测厅</a></dd>
      </dl></div>
    </body></html>"""
    detail2 = f"""<!doctype html><html><head><meta charset="utf-8">
      <title>白鹭旧闻_云帆书屋</title>
      <meta property="og:novel:book_name" content="白鹭旧闻" />
      <meta property="og:novel:author" content="苏晚晴" />
      <meta property="og:novel:category" content="历史" />
      <meta property="og:image" content="{root}/covers/702.jpg" />
    </head><body>{header}
      <div class="detail-box">
        <h2 class="book-title">白鹭旧闻</h2>
        <p>作者：苏晚晴</p>
        <p>分类：历史</p>
        <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div>
      </div>
      <div class="listmain"><dl>
        <dd><a href="/book/702/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/702/2.html">第二章 溪畔界碑</a></dd>
      </dl></div>
    </body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}_云帆书屋</title></head>
        <body>{header}<h2 class="chap-title">{title}</h2><div id="content">{_paras_html(paras)}</div><a href="{back}">目录</a></body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"{root}/book/701/": _route(detail1),
        f"{root}/book/702/": _route(detail2),
        f"{root}/book/701/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/701/")),
        f"{root}/book/701/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/701/")),
        f"{root}/book/701/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/701/")),
        f"{root}/book/702/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/702/")),
        f"{root}/book/702/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/702/")),
    }
    return GoldenSite(
        site_id="h1_site_name",
        title="页头 h1 占为站名，真实书名在 og:novel 与次级标题",
        entry_url=f"{root}/",
        target_phase="P1",
        expected_verified=False,
        known_failure_codes=[FC_NAME_MISMATCH_SITE_NAME, FC_NAME_CONSTANT_ACROSS_BOOKS],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            cover_contains="/covers/701.jpg",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            forbidden_names=["云帆书屋"],
            min_content_chars=200,
        ),
    )


# ---------------------------------------------------------------------------
# 8. P1 目标：无中文标签，仅靠 og:novel:* 与 JSON-LD
# ---------------------------------------------------------------------------
def _site_og_meta_only() -> GoldenSite:
    root = "https://og-only.golden.test"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>星澜阅读</title></head>
    <body><main><a href="/book/801/">星海拾遗</a><a href="/book/802/">白鹭旧闻</a></main></body></html>"""

    def detail(bid: int, name: str, author: str, kind: str, intro: str, chapters: list[tuple[str, str]]) -> str:
        ld = json.dumps(
            {
                "@context": "https://schema.org",
                "@type": "Book",
                "name": name,
                "author": {"@type": "Person", "name": author},
                "description": intro,
                "image": f"{root}/img/{bid}.jpg",
            },
            ensure_ascii=False,
        )
        dds = "\n".join(f"<dd><a href='{u}'>{t}</a></dd>" for t, u in chapters)
        return f"""<!doctype html><html><head><meta charset="utf-8">
          <title>{name}</title>
          <meta property="og:novel:book_name" content="{name}" />
          <meta property="og:novel:author" content="{author}" />
          <meta property="og:novel:category" content="{kind}" />
          <meta property="og:description" content="{intro}" />
          <meta property="og:image" content="{root}/img/{bid}.jpg" />
          <script type="application/ld+json">{ld}</script>
        </head><body>
          <section class="hero"><div class="t">{name}</div><div class="by">{author}</div><div class="sum">{intro}</div></section>
          <div class="listmain"><dl>{dds}</dl></div>
        </body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="content">{_paras_html(paras)}</div><a href="{back}">目录</a></body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"{root}/book/801/": _route(
            detail(
                801,
                "星海拾遗",
                "林墨",
                "奇幻",
                "归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。",
                [
                    ("第一章 归墟之始", "/book/801/1.html"),
                    ("第二章 浅湾出航", "/book/801/2.html"),
                    ("第三章 静水观测厅", "/book/801/3.html"),
                ],
            )
        ),
        f"{root}/book/802/": _route(
            detail(
                802,
                "白鹭旧闻",
                "苏晚晴",
                "历史",
                "由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。",
                [
                    ("第一章 秋雨舆图", "/book/802/1.html"),
                    ("第二章 溪畔界碑", "/book/802/2.html"),
                ],
            )
        ),
        f"{root}/book/801/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/801/")),
        f"{root}/book/801/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/801/")),
        f"{root}/book/801/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/801/")),
        f"{root}/book/802/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/802/")),
        f"{root}/book/802/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/802/")),
    }
    return GoldenSite(
        site_id="og_meta_only",
        title="无中文标签，依赖 og:novel:* 与 JSON-LD 元数据",
        entry_url=f"{root}/",
        target_phase="P1",
        expected_verified=False,
        known_failure_codes=[FC_AUTHOR_MISSING, FC_NAME_MISMATCH, FC_VERIFICATION_FAILED],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            cover_contains="/img/801.jpg",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=200,
        ),
    )


# ---------------------------------------------------------------------------
# 9. P1 目标：正文每章首尾夹杂未收录广告模板句
# ---------------------------------------------------------------------------
def _site_cross_page_ad_noise() -> GoldenSite:
    root = "https://ad-noise.golden.test"
    ad_top = "星岚整理校对无错版，书友们记得加入书签防止走失。"
    ad_bottom = "本段由青鸟手打组同步校勘，欢迎明日准时回访阅读。"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>星岚阁</title></head>
    <body><div><a href="/book/901/">星海拾遗</a><a href="/book/902/">白鹭旧闻</a></div></body></html>"""
    detail1 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗_星岚阁</title></head>
    <body><div class="info"><h1>星海拾遗</h1><p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/901/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/901/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/901/3.html">第三章 静水观测厅</a></dd>
      </dl></div></body></html>"""
    detail2 = """<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻_星岚阁</title></head>
    <body><div class="info"><h1>白鹭旧闻</h1><p>作者：苏晚晴</p>
      <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/902/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/902/2.html">第二章 溪畔界碑</a></dd>
      </dl></div></body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        full = [ad_top, *paras, ad_bottom]
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="content">{_paras_html(full)}</div><a href="{back}">目录</a></body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"{root}/book/901/": _route(detail1),
        f"{root}/book/902/": _route(detail2),
        f"{root}/book/901/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/901/")),
        f"{root}/book/901/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/901/")),
        f"{root}/book/901/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/901/")),
        f"{root}/book/902/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/902/")),
        f"{root}/book/902/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/902/")),
    }
    return GoldenSite(
        site_id="cross_page_ad_noise",
        title="正文首尾含自定义跨章重复广告模板句",
        entry_url=f"{root}/",
        target_phase="P1",
        expected_verified=False,
        known_failure_codes=[FC_CONTENT_HAS_AD_NOISE],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘", "航海笔记"],
            content_forbidden=[ad_top, ad_bottom],
            min_content_chars=200,
        ),
    )


# ---------------------------------------------------------------------------
# 10. P1 目标：正文含 display:none / font-size:0 隐藏干扰 span
# ---------------------------------------------------------------------------
def _site_hidden_noise_spans() -> GoldenSite:
    root = "https://hidden-noise.golden.test"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>幽兰文阁</title></head>
    <body><div><a href="/book/1001/">星海拾遗</a><a href="/book/1002/">白鹭旧闻</a></div></body></html>"""
    detail1 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗_幽兰文阁</title></head>
    <body><div class="info"><h1>星海拾遗</h1><p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/1001/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/1001/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/1001/3.html">第三章 静水观测厅</a></dd>
      </dl></div></body></html>"""
    detail2 = """<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻_幽兰文阁</title></head>
    <body><div class="info"><h1>白鹭旧闻</h1><p>作者：苏晚晴</p>
      <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/1002/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/1002/2.html">第二章 溪畔界碑</a></dd>
      </dl></div></body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        body = (
            f"<p>{paras[0]}<span style='display:none'>防盗乱码标记XYZ99</span></p>"
            f"<p>{paras[1]}<span class='ghost-tip' style='font-size:0'>隐藏水印段落ABC88</span></p>"
            f"<p>{paras[2]}</p><p>{paras[3]}</p>"
        )
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="content">{body}</div><a href="{back}">目录</a></body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"{root}/book/1001/": _route(detail1),
        f"{root}/book/1002/": _route(detail2),
        f"{root}/book/1001/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/1001/")),
        f"{root}/book/1001/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/1001/")),
        f"{root}/book/1001/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/1001/")),
        f"{root}/book/1002/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/1002/")),
        f"{root}/book/1002/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/1002/")),
    }
    return GoldenSite(
        site_id="hidden_noise_spans",
        title="正文含 display:none 与 font-size:0 隐藏干扰节点",
        entry_url=f"{root}/",
        target_phase="P1",
        expected_verified=False,
        known_failure_codes=[FC_CONTENT_HAS_HIDDEN_NOISE],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘", "航海笔记"],
            content_forbidden=["防盗乱码标记XYZ99", "隐藏水印段落ABC88"],
            hidden_forbidden=["防盗乱码标记XYZ99", "隐藏水印段落ABC88"],
            min_content_chars=200,
        ),
    )


# ---------------------------------------------------------------------------
# 11. P1 目标：单章分 3 页（末页链接变为下一章）
# ---------------------------------------------------------------------------
def _site_paginated_content() -> GoldenSite:
    root = "https://paged-ch.golden.test"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>分卷阁</title></head>
    <body><div><a href="/book/1101/">星海拾遗</a><a href="/book/1102/">白鹭旧闻</a></div></body></html>"""
    detail1 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗_分卷阁</title></head>
    <body><div class="info"><h1>星海拾遗</h1><p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/1101/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/1101/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/1101/3.html">第三章 静水观测厅</a></dd>
      </dl></div></body></html>"""
    detail2 = """<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻_分卷阁</title></head>
    <body><div class="info"><h1>白鹭旧闻</h1><p>作者：苏晚晴</p>
      <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/1102/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/1102/2.html">第二章 溪畔界碑</a></dd>
      </dl></div></body></html>"""

    def page_ch(title: str, paras: list[str], back: str, next_href: str, next_label: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="content">{_paras_html(paras)}</div>
        <div class="chapter-nav"><a href="{back}">目录</a><a class="next-btn" href="{next_href}">{next_label}</a></div>
        </body></html>"""

    ch1_p1 = _CH1_PARAS[:3]
    ch1_p2 = [
        "【第一章续页】他沿着礁石外缘走了数十步，在潮水退尽的石槽里发现了一串半圆凹痕，仿佛曾用来固定大型星盘支架。",
        "林墨取出炭笔与拓纸，将石槽上的刻度完整拓印下来，准备带回船舱细细比对。",
    ]
    ch1_p3 = [
        "【第一章终页】做完最后一项记录，东方海平线已隐约透出青白微光。他收起工具箱，转身回到泊船的小码头。",
        _CH1_PARAS[3],
    ]
    routes = {
        f"{root}/": _route(home),
        f"{root}/book/1101/": _route(detail1),
        f"{root}/book/1102/": _route(detail2),
        f"{root}/book/1101/1.html": _route(page_ch("第一章 归墟之始 (1/3)", ch1_p1, "/book/1101/", "/book/1101/1_2.html", "下一页")),
        f"{root}/book/1101/1_2.html": _route(page_ch("第一章 归墟之始 (2/3)", ch1_p2, "/book/1101/", "/book/1101/1_3.html", "下一页")),
        f"{root}/book/1101/1_3.html": _route(page_ch("第一章 归墟之始 (3/3)", ch1_p3, "/book/1101/", "/book/1101/2.html", "下一章")),
        f"{root}/book/1101/2.html": _route(page_ch("第二章 浅湾出航", _CH2_PARAS, "/book/1101/", "/book/1101/3.html", "下一章")),
        f"{root}/book/1101/3.html": _route(page_ch("第三章 静水观测厅", _CH3_PARAS, "/book/1101/", "/book/1101/", "返回目录")),
        f"{root}/book/1102/1.html": _route(page_ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/1102/", "/book/1102/2.html", "下一章")),
        f"{root}/book/1102/2.html": _route(page_ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/1102/", "/book/1102/", "返回目录")),
    }
    return GoldenSite(
        site_id="paginated_content",
        title="单章分 3 页（同章续页校验 + 不串入下一章）",
        entry_url=f"{root}/",
        target_phase="P1",
        expected_verified=False,
        known_failure_codes=[FC_NEXT_CONTENT_MISFIRE],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=160,
            expect_next_content_url=True,
            second_page_content_contains=["第一章续页", "半圆凹痕"],
            second_page_content_forbidden=["黎明前的薄雾", "木船顺着退潮"],
        ),
    )


# ---------------------------------------------------------------------------
# 12. P2 目标：搜索精确书名 302 直跳详情页，短词返回列表页
# ---------------------------------------------------------------------------
def _site_search_302_exact() -> GoldenSite:
    root = "https://search-302.golden.test"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>星桥小说</title></head>
    <body>
      <form action="/search" method="get"><input name="q" placeholder="搜索书名"><button>搜索</button></form>
      <div><a href="/book/1201/">星海拾遗</a><a href="/book/1202/">白鹭旧闻</a></div>
    </body></html>"""
    search_list = """<!doctype html><html><head><meta charset="utf-8"><title>搜索列表 - 星桥小说</title></head>
    <body><div class="search-results">
      <div class="book-row"><h3><a href="/book/1201/">星海拾遗</a></h3><p>作者：林墨</p>
        <p class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事。</p></div>
      <div class="book-row"><h3><a href="/book/1202/">白鹭旧闻</a></h3><p>作者：苏晚晴</p>
        <p class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记。</p></div>
    </div></body></html>"""
    detail1 = """<!doctype html><html><head><meta charset="utf-8"><title>星海拾遗_星桥小说</title></head>
    <body><div class="info"><h1>星海拾遗</h1><p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/1201/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/1201/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/1201/3.html">第三章 静水观测厅</a></dd>
      </dl></div></body></html>"""
    detail2 = """<!doctype html><html><head><meta charset="utf-8"><title>白鹭旧闻_星桥小说</title></head>
    <body><div class="info"><h1>白鹭旧闻</h1><p>作者：苏晚晴</p>
      <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div></div>
      <div class="listmain"><dl>
        <dd><a href="/book/1202/1.html">第一章 秋雨舆图</a></dd>
        <dd><a href="/book/1202/2.html">第二章 溪畔界碑</a></dd>
      </dl></div></body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body><h1>{title}</h1><div id="content">{_paras_html(paras)}</div><a href="{back}">目录</a></body></html>"""

    q_exact = quote_plus("星海拾遗")
    q_short = quote_plus("星海")
    q_empty = quote_plus("小说")
    empty_html = "<!doctype html><html><body><div class='empty'>未找到匹配结果</div></body></html>"
    routes = {
        f"{root}/": _route(home),
        # 完整书名直接 302 跳转详情页；“小说”无匹配；仅短词“星海”返回列表页
        f"GET {root}/search?q={q_exact}": _route("", status=302, location="/book/1201/"),
        f"GET {root}/search?q={q_short}": _route(search_list),
        f"GET {root}/search?q={q_empty}": _route(empty_html),
        f"GET {root}/search?*": _route(empty_html),
        f"{root}/book/1201/": _route(detail1),
        f"{root}/book/1202/": _route(detail2),
        f"{root}/book/1201/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/1201/")),
        f"{root}/book/1201/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/1201/")),
        f"{root}/book/1201/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/1201/")),
        f"{root}/book/1202/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/1202/")),
        f"{root}/book/1202/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/1202/")),
    }
    return GoldenSite(
        site_id="search_302_exact",
        title="搜索精确书名 302 直跳详情，短词复测返回列表",
        entry_url=f"{root}/",
        target_phase="P2",
        expected_verified=False,
        known_failure_codes=[FC_SEARCH_302_UNHANDLED],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=200,
            expect_search_supported=True,
        ),
    )


# ---------------------------------------------------------------------------
# 14. P3 目标：Tailwind 原子类卡片站（跨卡片不同原子类 + 无中文“作者：”标签）
# ---------------------------------------------------------------------------
def _site_tailwind_atomic_cards() -> GoldenSite:
    root = "https://tailwind-cards.golden.test"
    home = f"""<!doctype html><html><head><meta charset="utf-8"><title>极光书栈</title></head>
    <body class="bg-slate-50 text-gray-900">
      <header class="flex items-center justify-between px-4 py-3 bg-white border-b">
        <a class="text-lg font-bold" href="/">极光书栈</a>
        <form action="/search" method="get" class="flex gap-2">
          <input name="q" placeholder="搜索书名" class="px-3 py-1 border rounded-md" />
          <button class="px-3 py-1 bg-blue-600 text-white rounded-md">搜索</button>
        </form>
      </header>
      <main class="max-w-4xl mx-auto p-4">
        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="flex gap-3 p-4 rounded-lg border bg-white hover:shadow-md">
            <a class="shrink-0" href="/book/1301/"><img class="w-20 h-28 object-cover rounded" src="/img/1301.jpg" alt="星海拾遗" /></a>
            <div class="flex-1 min-w-0">
              <div class="text-base font-semibold text-gray-900"><a href="/book/1301/">星海拾遗</a></div>
              <div class="text-xs text-gray-500 mt-1">林墨 · 奇幻 · 连载</div>
              <p class="text-sm text-gray-600 line-clamp-2 mt-2">归墟古航道与黄铜罗盘交织出的海上探索故事，记录跨越潮汐的旅程。</p>
            </div>
          </div>
          <div class="flex gap-3 p-4 rounded-lg border bg-amber-50 border-amber-200 hover:shadow-lg">
            <a class="shrink-0" href="/book/1302/"><img class="w-20 h-28 object-cover rounded" src="/img/1302.jpg" alt="白鹭旧闻" /></a>
            <div class="flex-1 min-w-0">
              <div class="text-base font-semibold text-gray-900"><a href="/book/1302/">白鹭旧闻</a></div>
              <div class="text-xs text-gray-500 mt-1">苏晚晴 · 历史 · 完结</div>
              <p class="text-sm text-gray-600 line-clamp-2 mt-2">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</p>
            </div>
          </div>
        </div>
      </main>
    </body></html>"""
    search_html = f"""<!doctype html><html><head><meta charset="utf-8"><title>搜索 - 极光书栈</title></head>
    <body class="bg-slate-50 text-gray-900">
      <main id="search-results" class="max-w-4xl mx-auto p-4">
        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="flex gap-3 p-4 rounded-lg border bg-white hover:shadow-md">
            <a class="shrink-0" href="/book/1301/"><img class="w-20 h-28 object-cover rounded" src="/img/1301.jpg" alt="星海拾遗" /></a>
            <div class="flex-1 min-w-0">
              <div class="text-base font-semibold text-gray-900"><a href="/book/1301/">星海拾遗</a></div>
              <div class="text-xs text-gray-500 mt-1">林墨 · 奇幻 · 连载</div>
              <p class="text-sm text-gray-600 line-clamp-2 mt-2">归墟古航道与黄铜罗盘交织出的海上探索故事，记录跨越潮汐的旅程。</p>
            </div>
          </div>
          <div class="flex gap-3 p-4 rounded-lg border bg-amber-50 border-blue-200 hover:shadow-lg">
            <a class="shrink-0" href="/book/1302/"><img class="w-20 h-28 object-cover rounded" src="/img/1302.jpg" alt="白鹭旧闻" /></a>
            <div class="flex-1 min-w-0">
              <div class="text-base font-semibold text-gray-900"><a href="/book/1302/">白鹭旧闻</a></div>
              <div class="text-xs text-gray-500 mt-1">苏晚晴 · 历史 · 完结</div>
              <p class="text-sm text-gray-600 line-clamp-2 mt-2">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</p>
            </div>
          </div>
        </div>
      </main>
    </body></html>"""
    detail1 = f"""<!doctype html><html><head><meta charset="utf-8">
      <title>星海拾遗 - 极光书栈</title>
      <meta property="og:novel:book_name" content="星海拾遗" />
      <meta property="og:novel:author" content="林墨" />
      <meta property="og:image" content="{root}/img/1301.jpg" />
    </head><body class="bg-slate-50">
      <main class="max-w-3xl mx-auto p-6 bg-white rounded-xl shadow">
        <div class="flex gap-4">
          <img class="w-28 h-40 object-cover rounded" src="/img/1301.jpg" alt="星海拾遗" />
          <div class="flex-1">
            <h1 class="text-2xl font-bold text-gray-900">星海拾遗</h1>
            <div class="text-sm text-gray-600 mt-1">作者：林墨</div>
            <p class="text-sm text-gray-700 mt-3">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</p>
          </div>
        </div>
        <div class="mt-6 grid grid-cols-2 gap-2">
          <a class="p-2 rounded bg-gray-50 hover:bg-blue-50" href="/book/1301/1.html">第一章 归墟之始</a>
          <a class="p-2 rounded bg-gray-50 hover:bg-blue-50" href="/book/1301/2.html">第二章 浅湾出航</a>
          <a class="p-2 rounded bg-gray-50 hover:bg-blue-50" href="/book/1301/3.html">第三章 静水观测厅</a>
        </div>
      </main>
    </body></html>"""
    detail2 = f"""<!doctype html><html><head><meta charset="utf-8">
      <title>白鹭旧闻 - 极光书栈</title>
      <meta property="og:novel:book_name" content="白鹭旧闻" />
      <meta property="og:novel:author" content="苏晚晴" />
      <meta property="og:image" content="{root}/img/1302.jpg" />
    </head><body class="bg-slate-50">
      <main class="max-w-3xl mx-auto p-6 bg-white rounded-xl shadow">
        <div class="flex gap-4">
          <img class="w-28 h-40 object-cover rounded" src="/img/1302.jpg" alt="白鹭旧闻" />
          <div class="flex-1">
            <h1 class="text-2xl font-bold text-gray-900">白鹭旧闻</h1>
            <div class="text-sm text-gray-600 mt-1">作者：苏晚晴</div>
            <p class="text-sm text-gray-700 mt-3">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</p>
          </div>
        </div>
        <div class="mt-6 grid grid-cols-2 gap-2">
          <a class="p-2 rounded bg-gray-50 hover:bg-blue-50" href="/book/1302/1.html">第一章 秋雨舆图</a>
          <a class="p-2 rounded bg-gray-50 hover:bg-blue-50" href="/book/1302/2.html">第二章 溪畔界碑</a>
        </div>
      </main>
    </body></html>"""

    def ch(title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
        <body class="bg-slate-50"><main class="max-w-3xl mx-auto p-6 bg-white">
          <h1 class="text-xl font-bold">{title}</h1>
          <article class="prose mt-4 leading-8">{_paras_html(paras)}</article>
          <div class="mt-6"><a href="{back}">返回目录</a></div>
        </main></body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"GET {root}/search?*": _route(search_html),
        f"{root}/book/1301/": _route(detail1),
        f"{root}/book/1302/": _route(detail2),
        f"{root}/book/1301/1.html": _route(ch("第一章 归墟之始", _CH1_PARAS, "/book/1301/")),
        f"{root}/book/1301/2.html": _route(ch("第二章 浅湾出航", _CH2_PARAS, "/book/1301/")),
        f"{root}/book/1301/3.html": _route(ch("第三章 静水观测厅", _CH3_PARAS, "/book/1301/")),
        f"{root}/book/1302/1.html": _route(ch("第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/1302/")),
        f"{root}/book/1302/2.html": _route(ch("第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/1302/")),
    }
    return GoldenSite(
        site_id="tailwind_atomic_cards",
        title="Tailwind 原子类卡片站（跨卡片不同原子类 + 结构指纹聚类）",
        entry_url=f"{root}/",
        target_phase="P3",
        expected_verified=False,
        known_failure_codes=[],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            cover_contains="/img/1301.jpg",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            min_content_chars=200,
            expect_search_supported=True,
        ),
    )


# ---------------------------------------------------------------------------
# 15. 门禁站型：脏根首页 + 页脚 60 链接 SEO 标签云 + h3 章节标题 + 搜索跳登录页
# ---------------------------------------------------------------------------
def _site_dirty_home_h3_tagcloud_login_search() -> GoldenSite:
    root = "https://dirty-home-tagcloud.golden.test"
    tag_cloud_items = [
        f'<a href="/tag/t{i}.html">热门完本推荐词条{i}</a>' for i in range(1, 56)
    ] + [
        f'<a href="/misc/{i}.html">第{i}章 杂项番外合集</a>' for i in range(1, 6)
    ]
    tag_cloud_html = (
        '<div class="layout layout3"><h2>最新标签</h2>'
        f'<ul class="txt-list">{"".join(tag_cloud_items)}</ul></div>'
    )
    home = f"""<!doctype html><html><head><meta charset="utf-8">
      <title>星潮书阁_热门免费小说网</title>
      <meta name="description" content="星潮书阁提供热门免费小说在线阅读与最新章节更新。">
    </head><body>
      <header>
        <h1 class="logo"><a href="/">星潮书阁</a></h1>
        <form action="/search.html" method="post">
          <input name="s" type="text" placeholder="搜索书名或作者" />
          <button type="submit">搜索</button>
        </form>
      </header>
      <div class="layout layout-col1">
        <h2 class="layout-tit">经典推荐</h2>
        <div class="image"><a href="/book/1401/"><img src="/img/1401.jpg" alt="星海拾遗" /></a></div>
        <div class="intro">本站所有小说均为公开合集示例，仅用于展示目录与阅读排版效果，欢迎读者品鉴。</div>
      </div>
      <div class="layout layout2">
        <ul class="txt-list">
          <li><span class="s2"><a href="/book/1401/">星海拾遗</a></span><span class="s5">林墨</span></li>
          <li><span class="s2"><a href="/book/1402/">白鹭旧闻</a></span><span class="s5">苏晚晴</span></li>
        </ul>
      </div>
      {tag_cloud_html}
    </body></html>"""

    login_html = """<!doctype html><html><head><meta charset="utf-8">
      <title>会员登录_星潮书阁</title>
    </head><body>
      <h1>会员登录</h1>
      <p>搜索功能请先登录后使用。</p>
      <form action="/login.html" method="post">
        <input name="username" type="text" />
        <input name="password" type="password" />
        <button type="submit">登录</button>
      </form>
    </body></html>"""

    detail1 = f"""<!doctype html><html><head><meta charset="utf-8">
      <title>星海拾遗(林墨)_最新章节_星潮书阁</title>
      <meta property="og:novel:book_name" content="星海拾遗" />
      <meta property="og:novel:author" content="林墨" />
      <meta property="og:novel:category" content="奇幻航海" />
      <meta property="og:image" content="{root}/img/1401.jpg" />
      <meta name="description" content="归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。" />
    </head><body>
      <header><h1 class="logo"><a href="/">星潮书阁</a></h1></header>
      <div class="row-detail">
        <h2 class="layout-tit xs-hidden"><a href="/">星潮书阁</a> &gt; 奇幻航海 &gt; 星海拾遗</h2>
        <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐与星图的旅程。</div>
      </div>
      <div class="row-section">
        <ul class="section-list">
          <li><a href="/book/1401/1.html">第一章 归墟之始</a></li>
          <li><a href="/book/1401/2.html">第二章 浅湾出航</a></li>
          <li><a href="/book/1401/3.html">第三章 静水观测厅</a></li>
        </ul>
      </div>
      {tag_cloud_html}
    </body></html>"""

    detail2 = f"""<!doctype html><html><head><meta charset="utf-8">
      <title>白鹭旧闻(苏晚晴)_最新章节_星潮书阁</title>
      <meta property="og:novel:book_name" content="白鹭旧闻" />
      <meta property="og:novel:author" content="苏晚晴" />
      <meta property="og:novel:category" content="山城游记" />
      <meta property="og:image" content="{root}/img/1402.jpg" />
      <meta name="description" content="由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。" />
    </head><body>
      <header><h1 class="logo"><a href="/">星潮书阁</a></h1></header>
      <div class="row-detail">
        <h2 class="layout-tit xs-hidden"><a href="/">星潮书阁</a> &gt; 山城游记 &gt; 白鹭旧闻</h2>
        <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div>
      </div>
      <div class="row-section">
        <ul class="section-list">
          <li><a href="/book/1402/1.html">第一章 秋雨舆图</a></li>
          <li><a href="/book/1402/2.html">第二章 溪畔界碑</a></li>
        </ul>
      </div>
      {tag_cloud_html}
    </body></html>"""

    def ch(book_name: str, title: str, paras: list[str], back: str) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8">
          <title>{title}_{book_name}_星潮书阁</title>
        </head><body>
          <header><h1 class="logo"><a href="/">星潮书阁</a></h1></header>
          <div class="row-detail">
            <h2 class="layout-tit xs-hidden"><a href="/">星潮书阁</a> &gt; <a href="{back}">{book_name}</a> &gt; {title}</h2>
            <div class="word_read">
              <h3>{title}</h3>
              <div class="read_btn"><a href="{back}">章节目录</a></div>
              {_paras_html(paras)}
            </div>
          </div>
          {tag_cloud_html}
        </body></html>"""

    routes = {
        f"{root}/": _route(home),
        f"POST {root}/search.html": MockRoute(status=302, location=f"{root}/login.html"),
        f"{root}/login.html": _route(login_html),
        f"{root}/book/1401/": _route(detail1),
        f"{root}/book/1402/": _route(detail2),
        f"{root}/book/1401/1.html": _route(ch("星海拾遗", "第一章 归墟之始", _CH1_PARAS, "/book/1401/")),
        f"{root}/book/1401/2.html": _route(ch("星海拾遗", "第二章 浅湾出航", _CH2_PARAS, "/book/1401/")),
        f"{root}/book/1401/3.html": _route(ch("星海拾遗", "第三章 静水观测厅", _CH3_PARAS, "/book/1401/")),
        f"{root}/book/1402/1.html": _route(ch("白鹭旧闻", "第一章 秋雨舆图", _BOOK2_CH1_PARAS, "/book/1402/")),
        f"{root}/book/1402/2.html": _route(ch("白鹭旧闻", "第二章 溪畔界碑", _BOOK2_CH2_PARAS, "/book/1402/")),
    }
    return GoldenSite(
        site_id="dirty_home_h3_tagcloud_login_search",
        title="脏根首页 + h3 章节标题 + 页脚 60 链接 SEO 标签云 + 搜索跳登录页",
        entry_url=f"{root}/",
        target_phase="P0",
        expected_verified=True,
        known_failure_codes=[],
        routes=routes,
        ground_truth=GroundTruth(
            name="星海拾遗",
            author="林墨",
            cover_contains="/img/1401.jpg",
            toc_first="第一章 归墟之始",
            toc_last="第三章 静水观测厅",
            content_contains=["归墟海的潮水", "黄铜罗盘"],
            content_forbidden=[],
            forbidden_names=["经典推荐", "星潮书阁"],
            min_content_chars=200,
            expect_search_supported=False,
        ),
    )


def all_golden_sites() -> list[GoldenSite]:
    """返回全部 15 个黄金回归站型（13 异构站型 + 2 负向对照，覆盖 P0/P1/P2/P3）。"""
    return [
        _site_standard_static(),
        _site_table_gbk(),
        _site_search_header_nav_empty(),
        _site_volume_paginated_toc(),
        _site_same_author_cross_book(),
        _site_repeated_dialogue_content(),
        _site_h1_site_name(),
        _site_og_meta_only(),
        _site_cross_page_ad_noise(),
        _site_hidden_noise_spans(),
        _site_paginated_content(),
        _site_search_302_exact(),
        build_har_xhr_json_site(),
        _site_tailwind_atomic_cards(),
        _site_dirty_home_h3_tagcloud_login_search(),
    ]
