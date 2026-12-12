"""HAR 驱动站型样本（全合成，零联网）。

遵循 P2 接口挖掘规范：每个公开 JSON 接口均提供至少 2 组不同参数的样本请求，
便于后续差分推断参数模板并用第二个样本回放校验。
"""

from __future__ import annotations

import json

from app.models.schemas import HarPage
from fixtures.golden_corpus.models import (
    FC_ANALYSIS_ERROR,
    FC_HAR_XHR_UNEXTRACTED,
    GoldenSite,
    GroundTruth,
)


def _json_page(url: str, payload: dict, *, method: str = "GET") -> HarPage:
    return HarPage(
        url=url,
        final_url=url,
        method=method,
        status=200,
        mime_type="application/json; charset=utf-8",
        is_json=True,
        html=json.dumps(payload, ensure_ascii=False),
    )


def _html_page(url: str, html: str) -> HarPage:
    return HarPage(
        url=url,
        final_url=url,
        method="GET",
        status=200,
        mime_type="text/html; charset=utf-8",
        is_json=False,
        html=html,
    )


def build_har_xhr_json_site() -> GoldenSite:
    """HTML 为极简 SPA 空壳，真实书籍搜索/详情/目录/正文均来自 HAR 中捕获的公开 JSON 接口。"""
    root = "https://spa-api.golden.test"
    shell_html = """<!doctype html>
    <html lang="zh-CN">
    <head><meta charset="utf-8"><title>晴空阅读</title></head>
    <body>
      <div id="app">正在加载阅读内容...</div>
      <script src="/static/app.js"></script>
    </body>
    </html>"""

    ch1_body = (
        "暮色沉入港湾，石阶上的灯笼一盏接一盏亮起。林知微把折叠好的航海图塞进油布袋，听着码头远处传来的汽笛声。\n"
        "信纸上的墨迹还未干透，落款处只有一枚潮汐纹样的火漆印。她推开旧钟楼的木门，阁楼里的黄铜仪器正随着海风轻轻晃动。\n"
        "桌案上摊开的日志记录着三年前那场突如其来的迷雾，每一页边缘都留着细密的铅笔批注，指向海峡北侧尚未标注的灯塔。\n"
        "她将罗盘放在星图中央，指针微微偏转三度，停在一条几乎被海水吞没的古航道上。"
    )
    ch2_body = (
        "次日清晨，雾气像薄纱一样贴在海面上。小艇离开避风港后，船舷两侧不时掠过成群的白鸥。\n"
        "老船工把舵柄往左压了半寸，指着礁石缝隙里露出的一截铁锚说，那是二十年前测量船遗留的标记。\n"
        "林知微对照日志里的潮汐表，推算出正午退潮时暗礁之间会露出一条仅容小艇通行的水道。\n"
        "风声渐渐平息，远方灯塔的灰白轮廓终于在薄雾深处浮现出来。"
    )
    ch3_body = (
        "登上灯塔底层的石廊时，咸湿的海风扑面而来。铁门并未上锁，只是铰链积了一层厚厚的盐霜。\n"
        "旋转楼梯盘旋向上，墙面嵌着几块刻有刻度线的青铜铭牌，记录着历年海平面的起落。\n"
        "顶层透镜室里摆放着一台保养完好的光学折射仪，木盒中整齐收着三卷未曾寄出的观测手稿。\n"
        "她展开第一卷手稿，扉页上赫然写着旧港失踪测量队的完整航程坐标。"
    )

    har_pages = [
        _html_page(f"{root}/", shell_html),
        _html_page(f"{root}/book/301", shell_html),
        _html_page(f"{root}/book/302", shell_html),
        _html_page(f"{root}/read/301/1001", shell_html),
        _html_page(f"{root}/read/301/1002", shell_html),
        # 2 组搜索 XHR 样本（不同关键词，用于差分推断 q={{key}}）
        _json_page(
            f"{root}/api/v1/search?q=%E6%BD%AE%E6%B1%90",
            {
                "code": 0,
                "data": {
                    "list": [
                        {"id": 301, "name": "潮汐灯塔手记", "author": "陆青川", "cover": f"{root}/img/301.jpg", "intro": "关于海港与旧灯塔的悬疑纪事。"},
                        {"id": 302, "name": "风起青岚", "author": "周明远", "cover": f"{root}/img/302.jpg", "intro": "山城少年寻访古道秘闻的故事。"},
                    ]
                },
            },
        ),
        _json_page(
            f"{root}/api/v1/search?q=%E9%9D%92%E5%B2%9A",
            {
                "code": 0,
                "data": {
                    "list": [
                        {"id": 302, "name": "风起青岚", "author": "周明远", "cover": f"{root}/img/302.jpg", "intro": "山城少年寻访古道秘闻的故事。"},
                    ]
                },
            },
        ),
        # 2 组详情 XHR 样本（不同 bookId）
        _json_page(
            f"{root}/api/v1/book/detail?bookId=301",
            {
                "code": 0,
                "data": {
                    "id": 301,
                    "name": "潮汐灯塔手记",
                    "author": "陆青川",
                    "category": "悬疑",
                    "cover": f"{root}/img/301.jpg",
                    "intro": "暮色港湾与旧钟楼里的星图手稿，引出一段尘封二十年的古航道秘闻。",
                },
            },
        ),
        _json_page(
            f"{root}/api/v1/book/detail?bookId=302",
            {
                "code": 0,
                "data": {
                    "id": 302,
                    "name": "风起青岚",
                    "author": "周明远",
                    "category": "奇幻",
                    "cover": f"{root}/img/302.jpg",
                    "intro": "青岚山脉深处藏着一座古老驿站，风声吹过石桥带来远方的讯息。",
                },
            },
        ),
        # 2 组目录 XHR 样本（不同 bookId）
        _json_page(
            f"{root}/api/v1/book/chapters?bookId=301",
            {
                "code": 0,
                "data": {
                    "chapters": [
                        {"cid": 1001, "title": "第一章 暮色港湾"},
                        {"cid": 1002, "title": "第二章 迷雾水道"},
                        {"cid": 1003, "title": "第三章 顶层透镜室"},
                    ]
                },
            },
        ),
        _json_page(
            f"{root}/api/v1/book/chapters?bookId=302",
            {
                "code": 0,
                "data": {
                    "chapters": [
                        {"cid": 2001, "title": "第一章 山城古道"},
                        {"cid": 2002, "title": "第二章 青石驿站"},
                    ]
                },
            },
        ),
        # 2+ 组正文 XHR 样本（全局唯一 cid，无硬编码书 ID）
        _json_page(
            f"{root}/api/v1/chapter/content?cid=1001",
            {"code": 0, "data": {"title": "第一章 暮色港湾", "content": ch1_body}},
        ),
        _json_page(
            f"{root}/api/v1/chapter/content?cid=1002",
            {"code": 0, "data": {"title": "第二章 迷雾水道", "content": ch2_body}},
        ),
        _json_page(
            f"{root}/api/v1/chapter/content?cid=1003",
            {"code": 0, "data": {"title": "第三章 顶层透镜室", "content": ch3_body}},
        ),
    ]

    return GoldenSite(
        site_id="har_xhr_json_api",
        title="HAR 空壳 + 同源公开 JSON 接口站（双样本差分）",
        entry_url=f"{root}/",
        target_phase="P2",
        expected_verified=False,
        known_failure_codes=[FC_ANALYSIS_ERROR, FC_HAR_XHR_UNEXTRACTED],
        mode="har",
        har_pages=har_pages,
        ground_truth=GroundTruth(
            name="潮汐灯塔手记",
            author="陆青川",
            cover_contains="/img/301.jpg",
            toc_first="第一章 暮色港湾",
            toc_last="第三章 顶层透镜室",
            content_contains=["石阶上的灯笼", "黄铜仪器", "古航道"],
            content_forbidden=[],
            min_content_chars=180,
            expect_search_supported=True,
        ),
        notes="P2 目标：验证从 HAR 中挖掘 >= 2 组公开 XHR JSON 接口并导出免 WebView 的 JSONPath 规则。",
    )
