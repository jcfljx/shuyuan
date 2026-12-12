"""回归：403 中服务端提供的普通同地址刷新，严格有界且不执行脚本。"""
import httpx
import pytest

from app.core.config import Settings
from app.crawler.http_client import FetchPolicy, HttpFetcher

URL = 'https://reload.example/'
SHELL = '<html><meta charset="utf-8"/><title></title><div></div></html><script>window.location.href="/";</script>'


@pytest.mark.asyncio
async def test_explicit_same_url_reload_keeps_server_session_and_caches_only_real_page(monkeypatch):
    calls = []
    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(403,text=SHELL,headers={'Set-Cookie':'normal_session=ready; Path=/; Secure'})
        assert request.headers.get('cookie') == 'normal_session=ready'
        return httpx.Response(200,text='<h1>海港书库</h1>')
    async with HttpFetcher(Settings(min_request_interval=0),FetchPolicy(max_requests=3)) as fetcher:
        await fetcher._client.aclose()
        fetcher._client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(fetcher,'_check_policy',lambda _:None)
        result=await fetcher.fetch(URL)
        assert result.ok and result.reloaded and '海港书库' in result.text
        assert len(calls)==fetcher.request_count==2
        cached=await fetcher.fetch(URL)
        assert cached.from_cache and cached.ok and len(calls)==2


@pytest.mark.asyncio
@pytest.mark.parametrize('status,body,method,budget,expected', [
    (403,SHELL,'GET',4,2),
    (403,SHELL,'GET',1,1),
    (403,SHELL,'POST',4,1),
    (429,SHELL,'GET',4,1),
    (403,'<h1>403 Forbidden</h1>','GET',4,1),
    (403,SHELL.replace('href="/"','href="https://another.example/"'),'GET',4,1),
    (403,SHELL.replace('href="/"','href="/login"'),'GET',4,1),
    (403,'<form id="challenge-form"></form>'+SHELL,'GET',4,1),
    (403,'<img src="/captcha.png">'+SHELL,'GET',4,1),
    (403,'<title>Just a moment...</title>'+SHELL,'GET',4,1),
    (403,SHELL.replace('window.location', 'document.cookie="fake=1";window.location'),'GET',4,1),
])
async def test_reload_is_bounded_and_does_not_retry_access_controls(monkeypatch,status,body,method,budget,expected):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(status,text=body)
    async with HttpFetcher(Settings(min_request_interval=0),FetchPolicy(max_requests=budget)) as fetcher:
        await fetcher._client.aclose()
        fetcher._client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(fetcher,'_check_policy',lambda _:None)
        result=await fetcher.fetch(URL,method=method)
        assert not result.ok and len(calls)==fetcher.request_count==expected
