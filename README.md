# 智能书源生成器（Legado Book Source Generator）

输入一个小说网站网址，自动完成：**网站分析 → 搜索接口发现 → 详情/目录/正文识别 → 规则生成 → 本地测试 → 自动修复 → Legado 书源 JSON 导出**。

面向 Android「阅读」（Legado）3.25，Windows 本地运行，无需服务器、无需付费 API；支持原生桌面直开与浏览器界面两种方式。

> 本项目不是 Legado 官方项目。生成的 JSON 格式参照 Legado 公开的书源数据模型；但**是否能在真实 APP 中正常使用，本工具无法自动代替你验证**。详见 [验证边界](#验证边界重要)。

---

## 目录

- [核心能力](#核心能力)
- [验证边界（重要）](#验证边界重要)
- [快速开始](#快速开始)
- [本地测试站（无需外网）](#本地测试站无需外网)
- [使用流程](#使用流程)
- [项目结构](#项目结构)
- [Legado 3.25 版本与字段调研](#legado-325-版本与字段调研)
- [安全边界](#安全边界)
- [测试](#测试)
- [已知限制](#已知限制)
- [文档](#文档)
- [许可证](#许可证)

---

## 核心能力

| 模块 | 实现 |
| --- | --- |
| 网址输入 | 首页 / 移动端 / 分类页 / 详情页 / 目录页 / 正文页均可作为入口，按实际内容与链接关系确认用途，支持详情和目录合页 |
| 健壮性 | 15 站型 Golden Corpus 回归基线（P0~P3 全绿）、双书/双章 DOM Diff、Tailwind 原子类结构聚类、HAR 双样本 XHR/JSON 挖掘 |
| 网络兼容 | 自动跟随 Windows 系统代理、支持自定义代理、安全兼容 TUN Fake-IP（公网域名豁免，内网 IP 严格拦截）、DNS 抖动重试与浏览器连续超时熔断 |
| 样本发现 | 多候选、有上限的页面探索，支持从正文反查目录和详情；高级选项可指定同一本书的详情、目录及正文地址 |
| 分层访问 | 普通 HTTP → 可选 Playwright 渲染 → 用户辅助 HTML / HAR 导入 |
| 搜索发现 | HTML 表单（GET/POST、隐藏字段）、搜索链接、公开 JSON API、302 直跳短词复测、登录跳转识别、搜索结果分页参数 |
| 详情识别 | 书名、作者、封面、简介、分类、状态、字数、最新章节、目录入口；DOM/class/中文标签/`og:novel:*`/JSON-LD 多路候选 |
| 目录识别 | 章节容器、章节名/链接、相对链接、卷名（`isVolume`）识别、全量目录分页抓取合并与去重、简单倒序（`-`）与复杂倒序重排 |
| 正文提取 | 文本密度 + 链接密度 + 段落数 + 标点 + 语义容器综合评分；支持 `h2`/`h3` 章节标题抗页脚标签云干扰；同章分页闭环校验 |
| 正文净化 | 隐藏干扰节点转义 `replaceRegex`、跨章首尾窗口广告 Diff、广告/站点提示/导航噪音净化 |
| 规则生成 | 真实页面执行候选规则、评分、跨页面/跨章节交叉验证；优先短而稳定的 CSS |
| 智能修复 | 失败码驱动多路径修复（最多 3 轮，严格零退化约束）；已有书源可重新分析修复并自动备份 |
| AI 辅助 | OpenAI / OpenAI 兼容 / DeepSeek / Ollama / 无 AI；AI 返回必须经过 Pydantic + 真实页面执行校验 |
| 测试报告 | 搜索、详情、目录、正文、分页、净化、字段兼容性逐项状态；区分本地验证与 APP 实测 |
| 导出导入 | 单/多书源导出、格式化、下载、复制、导入、编辑、历史版本、批量检测 |
| 界面 | Windows 原生高分屏桌面窗口（C# WinForms）+ Vue 3 + TypeScript + Element Plus 网页工作台 |

## 验证边界（重要）

必须先区分三件事：

1. **JSON 文件格式正确**：可以被阅读软件导入 —— 本项目通过字段白名单与 JSON 结构校验；
2. **解析规则经过本地验证**：规则能在真实抓取的页面上执行并得到正确内容 —— 本项目用自研的 Legado 规则模拟器验证；
3. **真实 APP 导入与阅读测试**：只能在 Android 阅读 APP 中人工完成 —— **本项目没有、也无法自动完成这一步**。

因此：

- 测试报告中 `本地解析测试` 与 `Legado 兼容性检查` 是程序真实执行的；
- `真实 APP 导入测试` 永远标记为 **未实测**；
- 只有详情书名、目录列表、正文文本三个关键项实际通过，才会标记“本地验证通过”；
- 未通过的书源可以导出，但会被明确标记为“未验证草稿”。

## 快速开始

### 方式零：直接下载 Windows 安装包（推荐普通用户）

前往本仓库右侧 **Releases** 下载最新版 Windows 安装包：
- **标准安装版（推荐）**：`智能书源生成器-安装包-0.4.1.exe`（约 46 MB，双击按向导安装，自动创建桌面快捷方式，支持一键卸载，升级不丢个人书源库）
- **免安装便携版**：`智能书源生成器-便携版.zip`（解压后双击 `启动.bat` 即可运行）

无需安装 Python 或 Node.js，点开直接进入原生桌面窗口。

- EXE 未签名，Windows SmartScreen 提示时选择“更多信息 → 仍要运行”
- 自行重新构建安装包/便携版：`scripts/build_installer.ps1` / `scripts/build_exe.ps1`，详见 [packaging/README.md](packaging/README.md)

### 方式一：Windows 一键启动（源码运行）

1. 安装 [Python 3.10+](https://www.python.org/downloads/)（安装时勾选 *Add Python to PATH*）。
2. 安装 [Node.js 18+](https://nodejs.org/)（仅首次构建前端需要）。
3. 双击项目根目录的 `start.bat`。
4. 浏览器会自动打开 <http://127.0.0.1:8000>。

脚本会自动创建虚拟环境、安装依赖、构建前端并启动后端，默认只绑定 `127.0.0.1`。

### 方式二：Linux / macOS

```bash
./start.sh
```

### 方式三：手动启动

```bash
# 后端
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000

# 前端（开发模式，另开终端）
cd frontend
npm install
npm run dev        # http://127.0.0.1:5173，/api 自动代理到 8000
```

生产模式不需要单独启动前端：`npm run build` 后由 FastAPI 直接托管 `frontend/dist`。

## 本地测试站（无需外网）

仓库自带一个**原创虚构内容**的本地小说测试站与 15 站型离线 Golden Corpus：

```bash
python fixtures/server.py --port 18080
python -m fixtures.golden_corpus.scorer --check
```

## 使用流程

1. 输入小说网站网址（首页/详情页/目录页/正文页均可），可选填测试关键词；
2. 点击“开始生成”，查看实时进度与日志；
3. 完成后查看测试报告：只有关键项通过才显示“本地验证通过”；
4. 一键保存/复制 JSON → 在手机「阅读」APP 中导入 → **由你自行完成 APP 内实际验证**。

## 项目结构

详见中文对照文档：[项目文件中文清单与功能说明.md](项目文件中文清单与功能说明.md)

```text
backend/app/
  api/            FastAPI 路由（生成、书源、设置、系统、调试）
  crawler/        分层抓取、系统代理、限速、编码检测、可选浏览器渲染
  analyzer/       页面类型、站内探索、搜索、详情、目录、正文、净化、分页、HAR 挖掘
  rule_engine/    CSS 候选生成、Legado 规则模拟执行、书源 JSON 组装
  validator/      自动测试与结构化失败码报告
  repair/         失败码驱动自动修复与防退化校验
  exporter/       JSON 导入导出、脱敏
  storage/        SQLite 持久化
  ai/             可插拔 AI Provider 与结构化输出校验
  services/       任务编排、任务管理、已有书源检测修复
fixtures/         本地原创测试小说站与 15 站型 Golden Corpus
frontend/         Vue 3 网页界面
packaging/        Windows 原生桌面窗体（C#）与 PyInstaller 打包配置
docs/             用户/开发/API/架构/调研/测试文档
examples/         示例书源 JSON
scripts/          Windows 构建与测试辅助脚本
```

## Legado 3.25 版本与字段调研

调研结论（详细证据见 [docs/legado-research.md](docs/legado-research.md)）：

- 官方仓库 `gedoor/legado` 的书源数据模型位于 `data/.../entities/BookSource.kt` 与 `entities/rule/*.kt`；
- 书源规则字段以 `String` 保存 JSON（`ruleSearch` / `ruleBookInfo` / `ruleToc` / `ruleContent` / `ruleExplore`）；
- 本项目导出 3.22 与 3.26 均存在的保守字段集合，兼容 3.25；
- 不导出 `loginUi`、Cookie、Authorization、API Key 等敏感/登录配置。

## 安全边界

- 默认只监听 `127.0.0.1`；
- SSRF 防护：协议白名单、DNS 解析、每一跳重定向检查，阻断回环/内网/链路本地/云元数据地址；
- API Key 保存在 `data/secrets.json`，不写日志、不返回明文、不写入书源；
- HAR/请求头导入导出统一脱敏；
- 不实现验证码破解、反爬挑战绕过、登录绕过、付费墙绕过。

## 测试

```bash
# 后端全量测试（350 项本地回归 + 15 站型 Golden Corpus）
cd backend
python -m pytest

# 前端类型检查与构建
cd frontend
npm run typecheck
npm run build
```

## 已知限制

- 不保证支持所有小说网站；JS 重度渲染、强反爬挑战页、登录/付费墙网站会明确失败并给出原因（可使用浏览器辅助导入 HAR 离线分析）；
- 真实 APP 导入测试未执行，详见 [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md)。

## 文档

- [项目文件中文清单与功能说明](项目文件中文清单与功能说明.md)
- [用户使用说明](docs/USER_GUIDE.md)
- [开发者文档](docs/DEVELOPER.md)
- [API 接口文档](docs/API.md)
- [系统架构说明](docs/ARCHITECTURE.md)
- [Legado 书源规则调研](docs/legado-research.md)
- [测试报告](docs/TEST_REPORT.md)
- [已知问题与限制](docs/KNOWN_ISSUES.md)
- [项目状态](PROJECT_STATUS.md)

## 许可证

本项目代码使用 MIT 许可证（见 [LICENSE](LICENSE)）。Legado 本身为 GPL-3.0，本项目仅参考其公开数据模型与规则语法，未复制源代码。
