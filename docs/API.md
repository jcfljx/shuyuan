# API 接口文档

基础地址：`http://127.0.0.1:8000/api`
交互式文档：`http://127.0.0.1:8000/docs`

> 服务默认只监听 `127.0.0.1`，未实现用户认证。不要直接暴露到公网。

## 1. 生成任务

### POST /generate

创建书源生成任务（异步）。

请求：

```json
{
  "url": "https://example.com/",
  "options": {
    "use_ai": false,
    "use_browser": true,
    "auto_test": true,
    "auto_repair": true,
    "enable_explore": true,
    "test_keyword": "",
    "detail_sample_url": "",
    "toc_sample_url": "",
    "content_sample_url": "",
    "legado_version": "3.25",
    "test_mode": false
  }
}
```

三个 `*_sample_url` 为可选样本地址，最多 2048 字符；需与入口同源，并属于同一本书。留空时自动探索，填写后仍验证页面内容及关联关系。分析结果 `site.samples[].roles` 返回已确认用途列表，详情与目录合页可同时包含 `book_detail` 和 `toc`。
`use_browser` 默认开启，仍以普通 HTTP 优先，仅对普通动态外壳/中转页使用隔离浏览器。`/system/info` 的 `browser_available` 表示组件及系统浏览器实际存在，`browser_enabled` 表示配置是否允许使用。动态章节导出的地址带 WebView URL 选项；请求入口会分离并校验网络地址与加载选项。
0.4.1 在严格匹配服务器提供的空白短页同地址刷新提示时，允许 GET 正常刷新一次并重新检查内容，计入请求预算；分析 `notes` 记录该流程。普通拒绝访问与认证不进入刷新流程，外部 API 字段不变。

0.4.0 的自动探索在正文不足两章时继续取同一目录后续章节，始终受页面样本及请求预算限制；实际 HTTP 重试也计入 `requests_made`。目录比较多个候选并验证过滤前后有效章节集合一致，正文标题与目录核对，访问限制错误区分具体原因。原有响应字段不变。

0.3.5 的表单搜索按 accept-charset/页面编码转义参数；导出 `searchUrl` 携带适用的 `charset`，POST `body` 与独立检测均只转义一次。章节列表接受数字章节地址下的单字名称，最终章节标题与实际目录标题对照。分类入口排除总索引并按名称去重。

0.3.4 调整访问限制检测，HTML 仅按可见内容及明确验证表单判断，统计脚本不触发阻断。书籍候选和搜索词排除导航区；首章与简介重合时，使用实际目录地址、匹配章节标题及额外正文判断，生成预览和已有书源检测一致。

0.3.3 支持读取同源引用脚本中的字面量搜索表单，并验证普通搜索跳转后页面所引用的公开 JSON 搜索接口。搜索结果 ID 通过标准正则 `$1` 替换生成完整详情 URL；动态详情与章节地址均带 WebView 选项。路由 hash 参与请求缓存身份，各书籍/章节独立缓存。`draft.confidence` 保留原字段以兼容 API，界面名称为“本地检查通过率”。

辅助 HTML 模式（`assist.html` 非空时使用）：

```json
{
  "url": "https://example.com/book/1/",
  "options": { "test_mode": false },
  "assist": {
    "site_url": "https://example.com",
    "page_type": "book_detail",
    "html": "<html>…</html>",
    "encoding": "utf-8"
  }
}
```

HAR 抓包模式（用浏览器捕获的页面代替网络请求）：

```json
{
  "url": "https://example.com/",
  "options": { "test_mode": false },
  "har_only": true,
  "har_pages": [
    {
      "url": "https://example.com/",
      "status": 200,
      "method": "GET",
      "mime_type": "text/html; charset=utf-8",
      "html": "<html>…</html>"
    }
  ]
}
```

`har_only=true` 时缺失页面直接失败；为 `false` 时缺失页面回退真实网络。

响应：`200`

```json
{ "task_id": "b412d0216afb4e2c", "status": "pending" }
```

### GET /tasks/{task_id}

返回任务完整状态（含日志与结果）。

```json
{
  "id": "b412d0216afb4e2c",
  "status": "succeeded",
  "stage": "done",
  "progress": 1.0,
  "message": "书源已生成并通过本地验证（真实 APP 导入未实测）",
  "url": "http://127.0.0.1:18080/",
  "logs": [{ "time": "2026-12-08 22:39:53", "level": "success", "message": "…", "stage": "done" }],
  "result": {
    "task_id": "…",
    "source_id": 1,
    "site": { "site_name": "星海书阁", "search": { "supported": true }, "toc": { "chapter_count": 3 } },
    "draft": { "verified": true, "warnings": [], "book_source": { "bookSourceUrl": "…" } },
    "report": { "overall": "passed", "checks": [] },
    "repairs": [],
    "requests_made": 9,
    "elapsed_ms": 6719,
    "limitations": []
  },
  "error": ""
}
```

### GET /tasks/{task_id}/events

SSE 事件流。事件类型：`log` / `stage` / `progress` / `done`。

```text
event: progress
data: {"task_id":"…","type":"progress","stage":"toc","progress":0.65,"message":"正在识别章节目录…"}

event: done
data: {"task_id":"…","type":"done","progress":1.0,"data":{"status":"succeeded"}}
```

### POST /tasks/{task_id}/cancel

取消任务：`{"cancelled": true}`

### GET /tasks

最近任务列表（最多 20 条），用于页面刷新后恢复。

## 2. 书源管理

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/sources` | 书源列表 |
| GET | `/sources/{id}` | 书源详情（含 JSON、报告、警告） |
| PUT | `/sources/{id}` | 更新书源（保存前自动建历史版本） |
| DELETE | `/sources/{id}` | 删除书源 |
| POST | `/sources/import` | 导入 JSON（对象/数组/字符串） |
| POST | `/sources/export` | 导出选中或全部书源 |
| GET | `/sources/{id}/export` | 导出单个书源 |
| POST | `/sources/{id}/test` | 真实请求检测书源 |
| POST | `/sources/{id}/repair` | 重新分析并修复 |
| GET | `/sources/{id}/versions` | 历史版本 |
| POST | `/sources/{id}/versions/{version}/restore` | 恢复版本 |
| POST | `/sources/test-batch` | 批量检测（最多 20，并发 2） |

`POST /sources/{id}/test` 返回的 `verified` 为服务器统一计算的书源验证标记。
只有书名、目录、正文三项均通过且不含未实测 JS 规则，才可能为 `true`；
不要从 `report.overall == "partial"` 推断已验证。编辑或恢复版本后，当前 `report` 清空，必须重新检测。

### 导入

```json
{ "payload": [{ "bookSourceUrl": "https://…", "bookSourceName": "…" }] }
```

响应：

```json
{
  "imported": 1,
  "skipped": 0,
  "errors": [],
  "sources": [{ "id": 2, "name": "…", "url": "…", "verified": false }]
}
```

### 导出

`POST /sources/export`

```json
{ "ids": [1, 2], "allow_unverified": false }
```

- 未验证书源在 `allow_unverified=false` 时返回 `400`；
- 允许导出时会在注释与分组中加入“未验证草稿”标记；
- 响应为 `application/json`，**顶层始终是数组**（Legado 导入要求），即使只导出一个书源；
- 带 RFC 5987 中文文件名。

### 检测

`POST /sources/{id}/test?test_mode=false&keyword=小说`

响应：

```json
{
  "source_id": 1,
  "report": {
    "overall": "passed",
    "checks": [{ "name": "source_search", "label": "搜索规则", "status": "passed", "message": "…" }],
    "local_parse_verified": true,
    "legado_compat_verified": true,
    "app_import_tested": false
  },
  "explain": [],
  "repaired": false
}
```

### 修复

`POST /sources/{id}/repair?test_mode=false`

响应：`{ "source_id", "report", "diff": [{ "field", "before", "after" }], "before", "after", "verified" }`

## 3. 设置

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/settings` | 当前设置（API Key 仅返回掩码） |
| PUT | `/settings` | 更新设置（部分字段） |
| POST | `/settings/ai/test` | AI 连通性测试 |
| GET | `/settings/ai/providers` | 支持的 Provider 列表 |

更新示例：

```json
{
  "request_timeout": 15,
  "max_retries": 2,
  "test_mode": true,
  "allowed_test_hosts": ["127.0.0.1:18080"],
  "theme": "dark",
  "ai": {
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "api_key": "sk-…"
  }
}
```

响应中 `settings.ai` 永远不包含 `api_key`，另有 `api_key_masked` 字段。传空字符串会清除已保存的 Key。

## 4. 系统与调试

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/system/health` | 健康检查、目标版本、测试模式 |
| GET | `/system/info` | Python/平台/数据目录/前端是否已构建 |
| GET | `/system/fixtures` | 本地测试站样例地址 |
| GET | `/system/legado-fields` | 本项目使用的 3.25 字段与语法说明 |
| POST | `/debug/page` | 抓取页面并返回 HTML/文本/页面类型 |
| POST | `/debug/rule` | 在 HTML 或 URL 上执行一条规则 |
| POST | `/assist/har` | 从 HAR 中提取 HTML 页面（脱敏 Cookie/Authorization） |

调试规则：

```json
{
  "rule": "#content@html",
  "html": "<html>…</html>",
  "base_url": "https://example.com/book/1/"
}
```

响应：`{ "ok": true, "values": ["…"], "error": "", "elapsed_ms": 3 }`

## 5. 常见状态码

| 状态码 | 含义 |
| --- | --- |
| 200 | 成功 |
| 400 | 参数/URL/书源格式/导出策略错误 |
| 404 | 书源或任务不存在 |
| 500 | 内部错误（响应 detail 中带原因） |

## 6. 安全说明

- 无认证，仅限本机使用；
- 所有外部 URL 都经过 SSRF 校验；
- 本地回环地址只有在服务器 `test_mode` 开启且主机在白名单时才可访问；
- API Key 只保存在本地 `data/secrets.json`，不通过 API 返回明文。
