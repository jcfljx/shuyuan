# 示例书源

## fixture_verified_source.json

由本项目对本地原创测试站 `http://127.0.0.1:18080/` 实际生成，生成时测试报告为：

- `report.overall = passed`（15/15 检查）
- `draft.verified = true`
- 搜索：GET 表单，2 本结果
- 详情：书名、作者、封面、简介、分类、字数、最新章节、目录入口
- 目录：3 章
- 正文：214 字，跨章节 226 字
- 分页：正文“下一页”与“下一章”已区分
- 发现：4 本书

**注意**：

1. 文件顶层是 **JSON 数组**（`[ {...} ]`），即使只有一个书源也保持数组格式。阅读 APP 3.25 的本地导入按数组反序列化，单对象会报 `Expected BEGIN_ARRAY but was BEGIN_OBJECT`。
2. 该书源只指向本地测试站，需要先运行 `python fixtures/server.py --port 18080`，否则无法使用；
3. 它用于验证 JSON 结构、导入流程与规则风格，**不是真实可阅读的小说书源**；
4. 仍不能证明在阅读 APP 3.25 中一定成功，APP 内实测需人工完成。

## template_source.json

一个最小字段模板，替换 URL 与选择器后可作为手写书源的起点。字段均来自 Legado 官方数据模型，未包含任何敏感信息。

## 导出说明

- 导出为 UTF-8 JSON；
- 单个书源为对象，多个书源为数组；
- 未验证书源导出时会加“未验证草稿”注释与分组标记；
- 不写入 Cookie、Authorization、API Key、登录配置。
