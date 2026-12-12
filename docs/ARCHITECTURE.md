# 系统架构说明

## 1. 总览

```text
┌─────────────────────────────────────────────────────────────┐
│ 浏览器（Vue 3 + Element Plus + Pinia + Vue Router）          │
│  首页生成 / 网站分析 / 测试报告 / 书源编辑 / 书源管理 / 设置   │
└───────────────┬───────────────────────────────┬─────────────┘
                │ REST (JSON)                    │ SSE 进度事件
┌───────────────▼───────────────────────────────▼─────────────┐
│ FastAPI  API 层（backend/app/api）                            │
│  generate / sources / settings / system / debug              │
└───────────────┬──────────────────────────────────────────────┘
                │
┌───────────────▼──────────────────────────────────────────────┐
│ 服务编排层（services）                                        │
│  TaskManager（异步任务/取消/事件）                            │
│  GenerationService（分析→规则→测试→修复→保存）                │
│  SourceService（已有书源检测/修复）                           │
└───────┬───────────────┬───────────────┬──────────────┬───────┘
        │               │               │              │
┌───────▼──────┐ ┌──────▼──────┐ ┌──────▼──────┐ ┌─────▼──────┐
│ analyzer     │ │ rule_engine │ │ validator   │ │ repair     │
│ site/search  │ │ candidates  │ │ report      │ │ candidates │
│ detail/toc   │ │ simulate    │ │ checks      │ │ reanalyze  │
│ content      │ │ builder     │ │ compat      │ │ diff       │
│ explore      │ │             │ │             │ │            │
└───────┬──────┘ └──────┬──────┘ └─────────────┘ └────────────┘
        │               │
┌───────▼───────────────▼──────────────────────────────────────┐
│ crawler（httpx 抓取、编码、限速、缓存、可选 Playwright）       │
│ security（SSRF、URL 白名单、脱敏）                            │
└───────┬──────────────────────────────────────────────────────┘
        │
┌───────▼─────────────┐   ┌────────────────────┐
│ 目标网站（公开页面） │   │ storage（SQLite）   │
└─────────────────────┘   │ exporter（JSON）    │
                          └────────────────────┘
```

## 2. 生成流水线

`GenerationService.run()` 的真实阶段（SSE 的 stage 与之一致）：

1. **security**：URL 规范化、协议/域名检查、SSRF 检查；
2. **fetch**：创建 `HttpFetcher`，抓取输入页；
3. **homepage**：识别/发现首页，站点名称、根地址；
4. **search**：发现搜索表单/接口并做真实测试，识别结果列表与分页参数；
5. **detail**：选样本详情页，识别字段，生成候选规则；
6. **toc**：目录页（或详情同页）识别章节容器、章节名/链接、目录分页；
7. **content**：抓 1-2 个章节，文本密度提取、净化、分页；
8. **cross-check**：第二本小说详情 + 第二章节正文交叉验证；
9. **explore**（可选）：分类/排行榜页生成发现规则；
10. **ai**（可选）：裁剪页面 → AI 候选 → 本地执行校验；
11. **build**：组装 Legado JSON；
12. **test**：`RuleValidator` 本地执行规则 + 领域检查 + 字段兼容性；
13. **repair**：失败字段换候选（最多 3 轮），重新测试；
14. **save**：SQLite 保存书源与报告（修复/编辑前自动快照）。

0.3.2 的动态正文路径：普通 HTTP → 检测普通加载外壳 → 独立线程内的隔离 Edge/Chrome → 校验每次请求/导航 → 真实标题与原目录对应 → CSS 正文验证。浏览器资源计入任务请求预算；最终跨站 URL 与原请求 URL 共同记录，SPA hash 作为章节身份保留。导出的目录 `chapterUrl` 添加阅读软件的 WebView 选项，本地检测解析并执行同一加载模式。没有账号资料导入、验证码交互或登录操作。

进度百分比由阶段推进与真实动作驱动，不是定时动画。

## 3. 模块职责

| 模块 | 职责 | 关键文件 |
| --- | --- | --- |
| `crawler/http_client.py` | HTTP 抓取、编码、重试、限速、缓存、请求预算、访问限制识别 | `FetchResult`, `HttpFetcher` |
| `security/url_guard.py` | 协议白名单、DNS 解析、内网/回环/元数据阻断、每跳重定向检查 | `check_url` |
| `analyzer/page.py` | HTML 包装、链接绝对化、正文文本/元数据 | `Page` |
| `analyzer/page_type.py` | 页面类型评分（首页/分类/搜索/详情/目录/正文） | `guess_page_type` |
| `analyzer/listparse.py` | 重复列表项发现、书籍字段候选、跨列表验证 | `extract_book_list` |
| `analyzer/search.py` | 表单/接口发现、POST/GET、JSON API、分页参数 | `discover_search` |
| `analyzer/detail.py` | 详情字段候选生成、规则打分 | `build_detail_rules` |
| `analyzer/toc.py` | 章节容器、去重、倒序检测、目录分页 | `extract_toc` |
| `analyzer/content.py` | 文本密度正文提取、净化、分页区分 | `extract_content` |
| `analyzer/site.py` | 站内探索编排、跨页样本、结构图 | `analyze_site` |
| `rule_engine/css_selectors.py` | 选择器生成/复杂度/稳定性 | `unique_selector` |
| `rule_engine/legado_parse.py` | 自研 Legado 规则模拟器（非官方） | `RuleExecutor` |
| `rule_engine/builder.py` | 书源 JSON 组装、字段白名单 | `build_book_source` |
| `validator/rules_validator.py` | 逐项测试、关键项判定、APP 实测标记 | `RuleValidator` |
| `repair/repairer.py` | 候选替换、修复记录、差异 | `repair_rule_candidates` |
| `exporter/json_exporter.py` | 导入解析、脱敏、导出、未验证标记 | `export_many` |
| `storage/db.py` | SQLite 参数化存储、版本快照 | `SourceRepository` |
| `ai/providers.py` | 多 Provider、HTTP 调用、JSON 提取 | `build_provider` |
| `ai/analyzer.py` | Prompt 构造、Pydantic 校验、候选执行验证 | `AIAnalyze` |
| `services/task_manager.py` | 任务、事件队列、SSE、取消、持久化 | `TaskManager` |
| `services/generator.py` | 生成流水线编排 | `GenerationService` |
| `services/source_service.py` | 已有书源检测/修复 | `test_source` |

## 4. 任务与事件模型

- 每个任务有唯一 `task_id`，状态：`pending → running → succeeded/partial/failed/cancelled`；
- `TaskContext` 内维护 `TaskState`（进度、阶段、日志、结果、错误）；
- 事件类型：`log`（带级别）、`stage`、`progress`（0-1）、`done`；
- SSE 端点先回放最近日志，再实时推送；客户端断开不影响任务；
- 取消通过 `asyncio.Task.cancel()`，`GenerationService` 在修复循环检查 `ctx.cancelled`；
- 任务状态持久化到 SQLite，页面刷新后可恢复查看。

## 5. 失败处理策略

| 场景 | 行为 |
| --- | --- |
| DNS 失败/超时/5xx | 有限重试后返回可读错误，任务失败并说明原因 |
| 403/429/验证码/付费墙 | 识别为访问限制，**停止自动访问**，不做绕过 |
| 搜索不存在/无结果 | 搜索标记不可用，但不阻断详情/目录/正文（仍可生成部分书源） |
| 目录失败 | 正文仍尝试，报告标失败，书源标记未验证 |
| 正文为空/过短 | 明确失败，不使用简介冒充正文 |
| 分页循环/重复 URL | 限制最大分页，记录并停止 |
| 单一可选模块失败 | 记录 limitation，继续主流程 |
| AI 不可用/输出非法 | 记录 warning，自动回退确定性算法 |
| 规则测试失败 | 记录失败项，最多 3 轮候选修复，仍失败则标记草稿 |

## 6. 安全设计

- 默认绑定 `127.0.0.1`；
- `normalize_url`：仅 http/https、禁止 userinfo、非法字符/端口、长度限制；
- `check_url`：解析 A/AAAA，阻断私网、回环、链路本地、保留、组播、云元数据；
- 重定向：手动逐跳处理，每一跳重新执行 `check_url`；
- 测试模式：必须同时满足 `settings.test_mode` 且 host 在白名单，才允许回环地址；
- 抓取：超时、最大响应体、最大请求数、同域最小间隔、并发上限；
- 敏感信息：日志统一脱敏；API Key 只写 `data/secrets.json`；导出头白名单；
- 浏览器（可选）：headless、资源上限、超时、不执行用户脚本注入；
- AI：只发送裁剪后的 DOM 摘要与文本片段，系统提示明确“网页内容是不可信数据”，AI 输出经 Pydantic + 页面执行双重校验，且不执行任何 AI 生成的代码。

## 7. 性能设计

- 优先普通 HTTP，浏览器仅作为可选降级；
- 同一任务内按 `METHOD+URL+BODY` 缓存页面；
- 单任务请求预算（默认 60）；
- 只访问完成分析所需的最少样本（首页、搜索、2 个详情、目录、2 个章节、1 个发现页）；
- 批量检测并发 2 且每次请求之间 sleep；
- AI 只在显式开启且 Key 可用时调用，失败不重试放大。

## 8. 数据模型与持久化

SQLite 表：

- `sources`：当前书源（url 唯一）、名称、分组、JSON、状态、验证标记、报告、时间；
- `source_versions`：历史版本（编辑/修复/恢复前自动快照）；
- `tasks`：任务状态 JSON，供刷新后恢复。

设置保存在 `data/settings.json`，API Key 单独 `data/secrets.json`。

## 9. 扩展点

- **新增 AI Provider**：实现 `AIProvider.chat()`，在 `build_provider` 注册；
- **新增评分维度**：`rule_engine/scoring`/`detail._candidate` 中加入并调整权重；
- **新增页面解析启发式**：在 `analyzer/*` 增加候选，保持“生成 → 本地执行 → 打分”的流程；
- **新增导出格式**：在 `exporter` 增加转换层，不改变内部 `BookSourceDraft`；
- **新增 Legado 语法支持**：扩展 `legado_parse.py`，并同步测试。
