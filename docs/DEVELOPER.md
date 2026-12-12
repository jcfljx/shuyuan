# 开发者文档

## 1. 环境要求

- Python 3.12（使用 3.10+ 也可运行，开发与测试基于 3.12.14）
- Node.js 18+（Vite 6 要求）
- Windows / Linux / macOS

## 2. 本地开发

### 后端

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### 前端

```bash
cd frontend
npm install
npm run dev        # http://127.0.0.1:5173，/api 代理到 8000
```

生产构建：

```bash
npm run build      # 输出 frontend/dist，后端自动托管
npm run typecheck  # vue-tsc
```

### 测试

```bash
cd backend
python -m pytest                  # 当前 100 个测试，约 40–55s
python -m pytest tests/test_legado_parse.py -q
```

测试会自动在 `127.0.0.1:18080` 启动本地原创测试站（`fixtures/server.py`），并使用 `.test-data/` 作为隔离数据目录。

## 3. 代码结构

```text
backend/app/
├── main.py                 FastAPI 入口、SPA 托管
├── api/                    路由层（薄，只做参数校验和调用服务）
├── models/schemas.py       所有 Pydantic 模型（API 契约 + AI 输出校验）
├── core/config.py          设置加载/保存、环境变量覆盖
├── core/logging.py         日志 + 脱敏格式化
├── security/               SSRF、URL、脱敏
├── crawler/                HTTP 抓取、编码、限速、浏览器（可选）
├── analyzer/               网站探索与字段识别
├── rule_engine/            候选选择器、Legado 模拟器、JSON 组装
├── validator/              测试报告
├── repair/                 修复
├── exporter/               导入导出
├── storage/                SQLite
├── ai/                     Provider + AI 分析
└── services/               任务编排、生成、已有书源检测
```

## 4. 关键设计约束

1. **分析器不硬编码任何站点**：所有结构判断基于 URL、DOM、文本、链接密度、中文标签；
2. **候选规则必须可执行**：`legado_parse.RuleExecutor` 在真实页面执行后才采用；
3. **不执行不可信代码**：不执行任意 `@js:`，仅对已识别的 Base64 正文规则做受限等价解码；JS 书源仍视为未验证草稿，不执行 AI 生成的 JS/Python；
4. **AI 只是候选来源**：所有 AI 输出经过 Pydantic 校验 + 真实页面执行；
5. **测试报告诚实分级**：本地模拟 ≠ 官方引擎 ≠ APP 实测；
6. **失败不吞掉**：可选模块失败写入 limitations，主流程继续；关键失败标记草稿。

验证状态统一由 `core/verification.py` 计算：关键三项必须完整通过，JS 规则不取得本地已验证标记。
生成、检测、存储、修复与导出共用此标准；前端读取服务器 `verified`。
修复以完整报告比较替换前后结果，只有目标改善且其他检查不退化才提交，同时同步分析结果以供重新组装。

Windows 便携构建：`scripts/build_exe.ps1`；打包后隔离检查：`backend/.venv/Scripts/python.exe scripts/smoke_exe.py`。
Windows 安装版构建：`scripts/build_installer.ps1`；详见 [安装版制作说明](INSTALLER.md)。

## 5. 如何扩展

### 新增 AI Provider

1. 在 `ai/providers.py` 实现 `AIProvider.chat(system, user) -> ChatResult`；
2. 在 `build_provider` 中注册；
3. 在 `api/settings.py` 的 providers 列表中加入；
4. 前端设置页加入选项；
5. 补一个 `httpx.MockTransport` 单元测试。

### 调整规则评分

- 详情字段：`analyzer/detail.py::_candidate`（命中、语义一致、数量、复杂度）；
- 列表字段：`analyzer/listparse.py::_build_field_rule`（覆盖率）；
- 候选选择器稳定性：`rule_engine/css_selectors.py::selector_complexity`。

### 新增正文特征

在 `analyzer/content.py::_score_block` 增加特征，并在测试站添加对应样本/测试，避免只调权重不验证。

### 新增 Legado 语法

在 `rule_engine/legado_parse.py` 增加解析分支，同时在 `tests/test_legado_parse.py` 补用例，并在 `docs/legado-research.md` 记录依据。

### 新增第三方解析器

保持 `Page` / `RuleExecutor` 接口，替换实现即可；不要直接依赖具体网站。

## 6. 测试夹具（fixtures）

`fixtures/server.py` 是独立可运行的本地小说站：

- `/`：桌面首页；`/search?q=`：GET 搜索；`/post/`：POST 搜索；`/json/`：JSON API 入口；
- `/book/{id}/`：详情；`/book/{id}/toc`：目录；`/book/{id}/chapter/{n}/`：正文；
- `/m/...`：移动端详情+目录同页；`/gbk/book/{id}/`：GBK 编码；
- `/js/`：JS 外壳页；`/captcha`：访问限制提示；`/error/404`、`/error/500`。

所有数据在 `fixtures/books.py`，为原创虚构内容。

## 7. 调试技巧

- 前端报错：看浏览器 Console + 后端 `data/app.log`；
- 生成失败：先看任务日志里的 `error`，再使用 `POST /api/debug/page` 抓页面；
- 规则不命中：用编辑器调试器执行，或直接调用 `RuleExecutor`；
- 测试数据库损坏：删除 `data/legado_generator.db*` 重启；
- 想重置设置：删除 `data/settings.json`（API Key 在 `data/secrets.json`）。

## 8. 已知环境注意

- 本仓库开发机处于受限沙箱时，pip/npm 可能无法直接写入系统临时目录。标准用户环境不受影响；如果遇到，可把 `TEMP` 指向项目内目录，或按常规虚拟环境方式安装。
- Playwright 为可选依赖。安装后需要执行 `playwright install chromium` 才能使用浏览器渲染。
- 前端 Element Plus 为全量引入，构建包较大；后续可按需引入优化。

## 9. 打包 Windows EXE

```powershell
./scripts/build_exe.ps1
# 或
backend\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean packaging\legado_generator.spec
```

- 入口：`packaging/launcher.py`
- 配置：`packaging/legado_generator.spec`
- 输出：`dist/LegadoBookSourceGenerator.exe`
- 数据目录：`%LOCALAPPDATA%\LegadoBookSourceGenerator`（可用 `LEGADO_DATA_DIR` 覆盖）
- 打包时要把 `frontend/dist` 放入 EXE；修改前端后需先 `npm run build` 再重新打包。
- EXE 未签名，SmartScreen 可能提示未知发布者。
- 构建依赖 PyInstaller 6.11.1；pip 不可用时可用 `scripts/offline_install.py` 安装。

## 10. 提交约定

- 新增功能必须附测试；
- 不要把真实网站 HTML/正文/书源集合提交进仓库；
- 不要提交 `data/`、`node_modules`、`dist`、`secrets.json`；
- 涉及字段/语法变更时同步更新 `docs/legado-research.md`。
