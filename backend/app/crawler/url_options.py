"""阅读 URL 选项：网络地址与 WebView 请求选项分开校验。"""
import json
import re
from urllib.parse import urldefrag, urlsplit

WEBVIEW_SUFFIX = ',{"webView":true,"webViewDelayTime":8000}'


def split_url_options(value: str) -> tuple[str, dict]:
    parts = re.split(r',\s*(?=\{)', value, maxsplit=1)
    if len(parts) == 1:
        return value, {}
    options = json.loads(parts[1])
    if not isinstance(options, dict) or set(options) - {'webView', 'webViewDelayTime'}:
        raise ValueError('仅支持 webView 与 webViewDelayTime URL 选项')
    if 'webView' in options and not isinstance(options['webView'], bool):
        raise ValueError('webView 必须是布尔值')
    delay = options.get('webViewDelayTime', 0)
    if type(delay) is not int or not 0 <= delay <= 30000:
        raise ValueError('webViewDelayTime 超出允许范围')
    return parts[0], options


def url_key(value: str, *, strip_trailing: bool = True) -> str:
    value, _ = split_url_options(value)
    fragment = urlsplit(value).fragment
    key = value if fragment.startswith(('/', '!/')) else urldefrag(value)[0]
    return key.rstrip('/') if strip_trailing else key
