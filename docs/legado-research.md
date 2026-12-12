# Legado（阅读）书源规则调研

> 调研时间：2026-12-08
> 目标版本：阅读 3.25 系列
> 目的：确认书源 JSON 字段、规则语法、导入导出约定，避免凭空编造字段。

> 2026-12-11 补充：URL 选项 `webView` 与 `webViewDelayTime` 依据 [3.22 镜像 AnalyzeUrl](https://github.com/hectorqin/legado/blob/master/app/src/main/java/io/legado/app/model/analyzeRule/AnalyzeUrl.kt) 的选项及加载路径、[3.26 镜像 BackstageWebView](https://github.com/huajideshutiao/legado/blob/master/app/src/main/java/io/legado/app/help/http/BackstageWebView.kt) 的延时与跳转处理核对。0.3.2 为动态章节附带 `,{"webView":true,"webViewDelayTime":8000}`，正文仍使用实际渲染页面上验证过的 CSS 规则。本地浏览器实际加载通过，Android APP 尚未实测；没有复制镜像代码。

## 1. 官方仓库状态（重要）

调研开始时，官方仓库 `https://github.com/gedoor/legado` 的默认分支 `main` 仅剩：

- `README.md`
- `公告链接.png`

README 明确说明：因项目涉及版权问题、为承担相应法律责任，**已删除项目内容并停止一切侵权相关行为**。

因此无法直接从官方仓库取得 3.25 对应源码/tag。`releases` 与 `tags` API 也已无可用数据。

### 应对方式

1. 通过 GitHub forks 找到仍保留完整历史源码的镜像（例如 `huajideshutiao/legado`，GPL-3.0，含 `3.26.*` 标签；`hectorqin/legado`，含 `3.22.*` 标签）；
2. 通过 Software Heritage 确认该仓库曾被完整归档（`full` 访问记录）；
3. 对比 3.22 与 3.26 的数据模型，取**两版都存在**的字段作为 3.25 的保守导出集合；
4. 只参考数据模型与解析逻辑，不复制源代码。

> 许可证说明：Legado 为 GPL-3.0。本项目未复制其代码，仅参考公开的字段名、JSON 结构和规则语法；本项目代码使用 MIT。

## 2. 版本号与构建版本

来自 `app/build.gradle.kts`：

```kotlin
val version = providers.gradleProperty("appVersion").orNull ?: "3.${releaseTime()}"
versionCode = 10000 + gitCommits
versionName = version
```

结论：

- 阅读的版本名形如 `3.25.xxxxxx`（`3.` + 构建时间），**“3.25” 是系列版本，不是单个精确构建号**；
- `versionCode` 不是语义化版本，而是 `10000 + git 提交数`；
- 因此本项目把“兼容 3.25”定义为：使用 3.25 时期稳定存在、且 3.22 与 3.26 都存在的核心字段与语法。

## 3. BookSource 数据模型

路径（3.26 镜像）：`data/src/commonMain/kotlin/io/legado/app/data/entities/BookSource.kt`

核心字段（3.22 与 3.26 对照）：

| 字段 | 3.22 | 3.26 | 本项目导出 |
| --- | --- | --- | --- |
| bookSourceUrl | ✅ | ✅ | ✅ 必填 |
| bookSourceName | ✅ | ✅ | ✅ |
| bookSourceGroup | ✅ | ✅ | ✅ |
| bookSourceType | ✅ | ✅ | ✅（0=文本） |
| bookUrlPattern | ✅ | ✅ | ✅ 可空 |
| customOrder | ✅ | ✅ | ✅ |
| enabled | ✅ | ✅ | ✅ |
| enabledExplore | ✅ | ✅ | ✅ |
| concurrentRate | ✅ | ✅ | 不导出（留空） |
| header | ✅ | ✅ | ✅（无敏感头） |
| loginUrl / loginUi / loginCheckJs | ✅ | ✅ | ❌ 不导出 |
| bookSourceComment | ✅ | ✅ | ✅ |
| lastUpdateTime | ✅ | ✅ | ✅ |
| respondTime | ✅ | ✅ | ✅ |
| weight | ✅ | ✅ | ✅ |
| exploreUrl | ✅ | ✅ | 有发现规则时 |
| ruleExplore | ✅ | ✅ | 有发现规则时 |
| searchUrl | ✅ | ✅ | 搜索可用时 |
| ruleSearch | ✅ | ✅ | 搜索可用时 |
| ruleBookInfo | ✅ | ✅ | ✅ |
| ruleToc | ✅ | ✅ | ✅ |
| ruleContent | ✅ | ✅ | ✅ |
| jsLib | ❌ | ✅ | ❌ |
| enabledCookieJar | ❌ | ✅ | ❌ |
| enableDangerousApi | ❌ | ✅ | ❌ |
| coverDecodeJs | ❌ | ✅ | ❌ |
| variableComment | ❌ | ✅ | ❌ |
| exploreScreen / exploreStyle | ❌ | ✅ | ❌ |
| ruleReview | ❌ | ✅ | ❌ |

关键事实：

- `ruleSearch` / `ruleBookInfo` / `ruleToc` / `ruleContent` / `ruleExplore` 在 Kotlin 模型里是 **String?**（保存 JSON 字符串）。官方反序列化器同时接受“JSON 对象”与“JSON 字符串”两种形态；本项目导出为 **JSON 对象**，便于阅读与编辑，Legado 可正常解析。
- `bookSourceUrl` 是主键与身份标识，导出时必须是站点根地址（本项目取输入页最终重定向后的 origin）。
- 若 `ruleBookInfo.tocUrl` 为空，Legado 会回退使用详情页 URL 作为目录页；本项目在“详情+目录同页”时故意留空。

## 4. 各规则实体的字段

来自 `entities/rule/*.kt`：

### SearchRule
`checkKeyWord, bookList, name, author, intro, kind, lastChapter, updateTime, bookUrl, coverUrl, wordCount`（3.26 还新增 searchTags/hasMoreRule/nextPageUrl；本项目不导出）

### BookInfoRule
`init, name, author, intro, kind, lastChapter, updateTime, coverUrl, tocUrl, wordCount, canReName, downloadUrls`

### TocRule
`chapterList, chapterName, chapterUrl, isVolume, isVip, isPay, updateTime, nextTocUrl, preUpdateJs`

### ContentRule
`content, title, nextContentUrl, webJs, sourceRegex, replaceRegex, imageStyle, imageDecode, payAction, subContent, musicCover, shouldOverrideUrlLoading`

### ExploreRule / BookListRule
`bookList, name, author, intro, kind, lastChapter, updateTime, bookUrl, coverUrl, wordCount`

## 5. 规则语法（来自解析器源码）

路径：`data/src/commonMain/kotlin/io/legado/app/model/analyzeRule/AnalyzeRuleCore.kt`、`AnalyzeByJSoup.kt`

### 5.1 规则类型识别

```kotlin
ruleStr.startsWith("@CSS:", true) -> CSS
ruleStr.startsWith("@XPath:", true) -> XPath（去掉 7 个字符）
ruleStr.startsWith("@Json:", true) -> JSONPath
ruleStr.startsWith("$.") || ruleStr.startsWith("$[") -> JSONPath
ruleStr.startsWith("/") -> XPath
```

结论：CSS 是默认模式；`@CSS:`/`@XPath:`/`@Json:` 前缀、`$.`/`$[`、`/` 开头分别切换解析器。

### 5.2 取值的最后一段

`AnalyzeByJSoup.getResultLast()`：

```kotlin
"text" -> element.text()
"textNodes" -> element.textNodes()...
"ownText" -> element.ownText()
"html" -> elements.outerHtml()   // 注意是 outerHtml
"all" -> elements.outerHtml()
else -> element.attr(lastRule)
```

结论：

- `.book-name@text` 取文本；
- `.cover@href` / `img@src` 取属性，相对链接会自动转绝对；
- `@html` 返回 **outerHtml**；
- 列表规则（bookList/chapterList）返回元素后，字段规则如 `a@text`、`a@href` 会对每个元素执行；
- 如果列表项本身就是 `a`，字段规则 `text` / `href` 也有效。

### 5.3 正则替换

`AnalyzeRuleCore` 中 `##` 拆分：`选择器##匹配正则##替换文本`，第四段表示只替换一次。没有替换文本时表示删除匹配。本项目正文净化使用：

```text
#content@html##(?:请记住本站[^\n]{0,40}|(本站|本书)域名[^\n]{0,40})
```

### 5.4 内嵌变量与 JS

`{{...}}` 是 JS 规则占位；开始 `{` 的 URL 参数配置使用单独的对象。**本项目不生成 `@js:`，因为本地不执行任意 JS，无法验证。**

### 5.5 搜索 URL 的 GET/POST 配置

`AnalyzeUrlCore.kt`：

```kotlin
if (tmpUrl.contains("{")) { ... 解析 url 后面的 JSON ... }
option?.method ...
if (isPost()) { body = option?.body ... }
```

`UrlOption` 明确包含 `method`、`charset`、`body`、`headers`、`webJs`、`js`、`retry` 等字段。因此本项目生成 POST 搜索：

```json
"searchUrl": "https://site/search, { \"method\": \"POST\", \"body\": \"keyword={{key}}&type=all\" }"
```

GET 搜索直接：

```json
"searchUrl": "https://site/search?q={{key}}&page={{page}}"
```

### 5.6 正文 replaceRegex

`BookContent.kt`：

```kotlin
val replaceRegex = contentRule.replaceRegex
if (!replaceRegex.isNullOrEmpty()) {
    contentStr = analyzeRule.getString(replaceRegex, contentStr)
}
```

说明 `replaceRegex` 本身是一条“以正文为内容”的规则，而不是单纯的 regex 字段。由于本地无法完整复刻其内容上下文，本项目优先把净化写进 `content` 的 `##` 段，`replaceRegex` 留空，避免未经验证的用法。

## 6. 本项目采用的导出策略

1. 只导出第 3 节标 ✅ 的 3.25 保守字段；
2. 规则值用 JSON 对象，不用字符串；
3. 不导出登录、Cookie、Authorization、API Key、jsLib；
4. `content` 规则使用 `@html` + `##` 正则净化；
5. `tocUrl` 在详情与目录同页时留空；
6. 所有导出先经过字段白名单与 JSON 结构校验。

## 7. 未验证 / 明确保留的差异

- 本项目的 `legado_parse.py` 是自研模拟器，只覆盖常见语法（CSS/XPath/JSONPath/`@` 取值/`##`/索引），不是官方引擎；
- JS 规则、复杂 JSoup 语法、登录态、CookieJar、动态渲染后的规则未验证；
- 未在真实 3.25 APP 内做导入测试；
- 3.25 精确构建号无法确认（官方仓库下架）。

## 8. 参考来源

- `https://github.com/gedoor/legado`（README：内容因版权原因删除）
- `https://github.com/huajideshutiao/legado`（GPL-3.0，3.26 源码镜像）
- `https://github.com/hectorqin/legado`（3.22 标签）
- Software Heritage：`https://archive.softwareheritage.org/`（确认历史归档存在）
- 具体文件：
  - `entities/BookSource.kt`
  - `entities/rule/SearchRule.kt` / `BookInfoRule.kt` / `TocRule.kt` / `ContentRule.kt` / `ExploreRule.kt` / `BookListRule.kt`
  - `model/analyzeRule/AnalyzeRuleCore.kt`
  - `model/analyzeRule/AnalyzeByJSoup.kt`
  - `model/analyzeRule/AnalyzeUrlCore.kt`
  - `model/webBook/BookContent.kt`
  - `app/build.gradle.kts`
