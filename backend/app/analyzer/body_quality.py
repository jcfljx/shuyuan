"""正文证据检查，供样本发现、规则验证和已有书源检测共用。"""
from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from app.analyzer.listparse import looks_like_book_url
from app.analyzer.page import Page, clean_text, is_chapter_title, link_density


def listing_reason(block: Tag) -> str:
    links = block.find_all('a', href=True)
    books = {urljoin('https://sample.invalid/', str(a['href'])) for a in links
             if looks_like_book_url(urljoin('https://sample.invalid/', str(a['href'])), clean_text(a.get_text()))}
    linked_headings = sum(h.find('a', href=True) is not None for h in block.find_all(['h2', 'h3', 'h4', 'dt']))
    repeated_items = len(block.find_all(['li', 'dd']))
    if len(books) >= 3 and (linked_headings >= 3 or repeated_items >= 3):
        return '命中多本书的推荐/列表区域，不能作为章节正文'
    if len(links) >= 8 and link_density(block) > .35:
        return '命中链接密集的目录或导航区域，不能作为章节正文'
    return ''


def page_listing_reason(page: Page) -> str:
    # 真实章节可以在正文以外包含推荐区；有章节标题时交给选中容器检查。
    headings = page.select('h1, .chapter-title, .read-title, #chaptername')
    if any(is_chapter_title(clean_text(h.get_text())) for h in headings):
        return ''
    # 许多站点将 h1 用作站点 logo，而章节标题放在无链接的 h2/h3 或 <title> 首段中
    sub_headings = page.select('h2, h3')
    if any(not h.find('a') and is_chapter_title(clean_text(h.get_text())) for h in sub_headings):
        return ''
    title_head = re.split(r'[_\-|｜]', page.title or '', maxsplit=1)[0].strip()
    if title_head and is_chapter_title(title_head):
        return ''
    if any(not h.find('a') and clean_text(h.get_text()) not in
           {'首页', '排行榜', '推荐小说', '强力推荐', '最近更新小说列表', '小说分类'} for h in page.select('h1')):
        return ''
    return listing_reason(page.soup)


def navigation_shell(html: str, url: str) -> bool:
    path = urlsplit(url).path
    if not re.search(r'(?:^|[/_.-])(?:verify|verification|challenge|captcha|userverify)(?:[/_.-]|$)', path, re.I):
        return False
    soup = BeautifulSoup(html or '', 'lxml')
    scripts = ' '.join(s.get_text() for s in soup.find_all('script')).lower()
    for el in soup(['script', 'style', 'noscript']):
        el.decompose()
    return len(clean_text(soup.get_text())) < 120 and any(
        token in scripts for token in ('location', 'document.cookie', 'captcha'))


def apply_replace_regex(text: str, replace_regex: str) -> str:
    """按 Legado 3.25 ruleContent.replaceRegex 约定逐行执行正则替换。"""
    if not text or not replace_regex:
        return text
    out = text
    for raw_line in replace_regex.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("##"):
            parts = line[2:].split("##")
            pattern = parts[0]
            replacement = parts[1] if len(parts) >= 2 else ""
        else:
            pattern = line
            replacement = ""
        if not pattern:
            continue
        try:
            out = re.sub(pattern, replacement, out, flags=re.S)
        except re.error:
            continue
    return clean_text(out, keep_newlines=True)


def html_text(html: str) -> str:
    soup = BeautifulSoup(html or '', 'lxml')
    for el in soup(['script', 'style']):
        el.decompose()
    return clean_text(soup.get_text('\n'), keep_newlines=True)


@dataclass
class BodyCheck:
    text: str
    char_count: int
    paragraph_count: int
    reason: str = ''

    @property
    def ok(self) -> bool:
        return not self.reason


def assess_body(
    html: str,
    *,
    page: Page,
    intro: str = '',
    expected_title: str = '',
    replace_regex: str = '',
) -> BodyCheck:
    text = apply_replace_regex(html_text(html), replace_regex)
    count = len(re.sub(r'\s', '', text))
    reason = ''
    if navigation_shell(page.html, page.url):
        reason = '章节请求返回验证/中转页，未获得正文'
    elif count < 100:
        reason = f'正文规则未命中或过短（{count} 字）'
    else:
        fragment = BeautifulSoup(html or '', 'lxml')
        reason = listing_reason(fragment) or page_listing_reason(page)
        if not reason and intro and (intro[:20] in text or text[:20] in intro):
            expected = re.sub(r'\s', '', expected_title)
            heading_matches = bool(expected) and any(re.sub(r'\s', '', page.text_of(h)) == expected for h in page.select('h1, .chapter-title, #chaptername'))
            extra = count - len(re.sub(r'\s', '', intro))
            if not (heading_matches and extra >= 100):
                reason = '误把小说简介当成正文，已判定失败'
    return BodyCheck(text, count, len([line for line in text.splitlines() if line.strip()]), reason)


def evaluate_content_rule(
    page: Page,
    rule: str,
    intro: str = '',
    expected_title: str = '',
    replace_regex: str = '',
) -> BodyCheck:
    from app.rule_engine.legado_parse import RuleExecutor
    result = RuleExecutor(page.html, page.url).execute(rule)
    check = assess_body(
        '\n'.join(result.values),
        page=page,
        intro=intro,
        expected_title=expected_title,
        replace_regex=replace_regex,
    )
    if result.error:
        check.reason = f'正文规则执行失败：{result.error}'
    return check
