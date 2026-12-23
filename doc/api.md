# API 说明

[返回 README](../README.md) · [使用指南](usage.md) · [Research MCP](../plugins/paper-lantern-research-mcp/README.md)

本文描述 `server.py` 提供的本地 HTTP API。默认服务地址为 `http://127.0.0.1:8000`；修改端口后请同步调整客户端地址。服务绑定本机回环地址，面向个人本地使用，未提供多用户鉴权。

## 请求与响应约定

- 除 PDF 上传外，POST 请求使用 `Content-Type: application/json`，正文编码为 UTF-8。
- 普通响应为 JSON；PDF 下载返回 `application/pdf`，流式 AI 响应返回 `text/event-stream`。
- 常见错误结构为 `{"error":"错误信息","detail":"可选详情"}`。部分文件下载或未知路由错误由 HTTP 服务器返回 HTML，客户端应先检查状态码与 Content-Type。
- 常见状态码：`200` 成功，`202` 导入任务已接受，`400` 参数错误，`403` 操作受限，`404` 资源不存在，`409` 冲突或同步取消，`500` 服务或 AI 配置错误。上游 AI 请求失败可能透传其 HTTP 状态码。
- `paper` 同时用于论文和独立笔记；新建笔记接口的响应字段为 `note`。ID 应从响应中获取。

## 文献库与文件

| 方法 | 路径 | 参数与返回 |
| --- | --- | --- |
| GET | `/api/health` | 返回 `{ok, app, root}`，其中 `root` 为文献库路径 |
| GET | `/api/library` | 返回 `{root, tree}`，包含分类与条目树 |
| GET | `/api/library/paper?id=<id>` | 返回 `{paper}`，包含笔记、批注、讨论和可用的文本缓存 |
| POST | `/api/library/upload` | multipart 上传，返回 `{paper, tree, sync}` |
| POST | `/api/library/note` | 创建独立笔记，返回 `{note, tree, sync}` |
| POST | `/api/library/paper` | 保存条目或执行分类、删除、阅读状态操作 |
| POST | `/api/library/category` | 创建、重命名、移动或删除分类 |
| GET | `/api/library/pdf?id=<id>` | 读取原始 PDF，支持 Range 请求；添加 `notes=1` 下载已保存笔记的 PDF |
| GET | `/api/library/export?id=<id>` | 下载带批注的 PDF；添加 `type=notes` 导出已保存笔记 |
| POST | `/api/library/notes/pdf` | 使用 `{id, notes}` 将请求中的 Markdown 导出为 PDF，不保存该正文 |

PDF 和笔记导出依赖见[使用指南](usage.md#写阅读笔记)。

### 上传 PDF 与新建笔记

上传使用 `multipart/form-data`：`pdf` 为必填文件字段，`title` 为可选标题，`categoryIds` 为可选分类列表，可使用 JSON 数组字符串或多个同名字段。

```powershell
curl.exe -F "pdf=@paper.pdf" http://127.0.0.1:8000/api/library/upload
```

新建笔记使用 JSON，`title` 缺省时为“新建笔记”。创建后通过 `/api/library/paper` 保存正文：

```json
{"title":"阅读记录","categoryIds":[]}
```

### 多分类约定

导入、新建笔记和分类归属操作支持 `categoryIds` 数组，优先于旧的单分类字段 `categoryId`、`category`。数组元素使用分类 ID，而非显示名称；可从分类树或创建分类的响应中获取。

条目返回平行的 `categoryIds`、`categoryNames` 数组，并保留单分类兼容字段。无归属的条目显示在“未分类”中。同一 PDF 重复导入时，会向已有条目增加指定分类。

`POST /api/library/paper` 的分类操作：

| action | 含义 |
| --- | --- |
| `set_categories` | 替换全部归属，`categoryIds: []` 清空归属 |
| `add_categories` | 增加归属，保留其他归属 |
| `remove_categories` | 移除指定归属，保留其他归属 |
| `move` | 兼容操作，替换分类归属 |
| `move-many` | 使用 `ids` 数组批量替换分类归属 |

```json
{"id":"<paper-id>","action":"set_categories","categoryIds":["<category-id-a>","<category-id-b>"]}
```

单条操作返回 `{paper, tree, sync}`；`move-many` 返回 `{papers, tree, sync}`。

### 保存内容与阅读状态

`POST /api/library/paper` 默认 `action` 为 `save`。请求必须包含 `id`，可按需提交以下字段：

- 内容与元数据：`title`、`notes`（Markdown 字符串）、`doi`、`basicInfo`、`summary`、`overviewInfo`。
- 批注与讨论：`highlights`（数组）、`discussion`（数组或包含线程的对象）。提交这些字段会替换相应已保存内容，客户端应先读取并合并。
- 分类：`categoryIds`。
- 本地状态：`read`、`todo`（布尔值），或 `flags`（完整的标志 ID 数组），仅保存在本机，不触发云同步。`flags` 替换当前全部标志，空数组清空；内置 ID `read`、`todo` 与原有布尔字段保持兼容。
- 文本缓存：`extractedText`（字符串）。

```json
{"id":"<paper-id>","notes":"# 阅读记录\n\n待复现的方法……","todo":true}
```

`action: "view"` 更新最近阅读时间，返回 `{id, viewedAt}`。

### 文献标志

`GET /api/library/flags` 返回 `{flags: [{id, name, builtin, color, icon}]}`，包含内置“已读”“待办”和已创建的自定义标志。`color` 为 `#RRGGBB` 格式的图标颜色，默认为 `#73777d`；`icon` 默认为 `flag`。`GET /api/library` 也提供同一 `flags` 列表；每篇文献的 `flags` 字段表示已选择的标志 ID。

`POST /api/library/flags` 接受 `{name: "精读"}`，创建可重复使用的自定义标志，返回 `{flag, flags}`。名称限 1–24 个字符，同名标志会复用已有 ID；最多创建 100 个自定义标志。创建定义后，通过保存接口分配给文献：

```json
{"id":"<paper-id>","flags":["read","<custom-flag-id>"]}
```

同一标志接口也接受 `{id: "todo", color: "#4776a8", icon: "star"}`，其中 `color`、`icon` 均可单独提交，返回 `{flag, flags}`。`icon` 支持 `flag`、`star`、`bookmark`、`circle`、`heart`、`bolt`、`check`、`tag`。支持内置和自定义标志，保留未提交的设置，不修改文献分配状态或触发云同步。

批量管理使用 `POST /api/library/paper` 的 `flags-many` 操作。`ids` 为文献 ID 数组，`flags` 为需要添加或移除的标志 ID 数组，`operation` 为 `add` 或 `remove`；每篇文献的其他标志保持不变。返回 `{papers, tree, sync: null}`，全部 ID 验证通过后才保存，不触发云同步。

文献库前端提交 `response: "flags"` 获取轻量响应：`{papers: [{id, read, todo, flags, viewedAt}], sync: null}`，只更新本地列表中的标志，不重新读取或返回整库正文、讨论及笔记。未指定该字段时保留完整响应。

```json
{"action":"flags-many","ids":["<paper-id-a>","<paper-id-b>"],"flags":["todo","<custom-flag-id>"],"operation":"add"}
```

定义和选择状态保存在文献库目录的 `paperlantern-flags.json`，与最近阅读记录共用本机状态文件。旧版 `read`、`todo` 更新仍可使用，并保留其他自定义标志。

`action: "delete"` 使用 `id` 归档条目；`delete-many` 使用 `ids` 数组批量归档，返回中包含 `deleted` 数量。当前 HTTP 删除操作会将条目移入可恢复归档；恢复与永久删除工具见 MCP 文档。

### 分类管理

`POST /api/library/category` 支持：

| action | 请求字段 |
| --- | --- |
| `create` | `name`，可选 `parentId` |
| `rename` | `id`、`name` |
| `move` | `id`，可选 `parentId`、`beforeId`、`afterId` |
| `delete` | `id` |

创建、重命名和移动返回 `{categoryId, tree, sync}`；删除返回 `{tree, sync}`。分类变化后应使用返回的树刷新客户端。

## 异步链接导入

1. `POST /api/library/import/start` 创建或复用任务。
2. `GET /api/library/import/status?jobId=<job-id>` 查询进度。
3. 如需停止，`POST /api/library/import/cancel`，正文为 `{"jobId":"<job-id>"}`。

开始请求支持 `url`、`pdfUrl` 或 `arxivId`，按 `pdfUrl`、`url`、`arxivId` 顺序取第一个非空值；另可传入 `title` 和 `categoryIds`。

```json
{"url":"https://arxiv.org/abs/1706.03762","categoryIds":[]}
```

响应为 `{job}`，新任务通常返回 `202`，复用已完成任务时返回 `200`。`job` 包含 `jobId`、`state`、`stage`、`downloadedBytes`、`totalBytes`、`finalUrl`、`paperId`、`existingItem`、`error` 和 `canSafelyRetry` 等字段。用返回的 `jobId` 继续查询，成功完成后使用 `paperId` 获取条目。

相同来源、标题和分类的有效任务可复用。取消只在开始写入文献库前生效，客户端应以查询返回的任务状态为准。旧路径 `/api/library/remote-pdf` 和 `/api/library/arxiv` 当前也进入同一异步流程，不应期待同步返回 `paper`。

## AI 接口

调用前需配置模型服务。正文文本由客户端提取，多数接口通过 `paperText` 提交，自动高亮通过 `pages` 提交分页文本；AI 生成结果需另行调用条目保存接口持久化。

以下路径均使用 POST：

| 路径 | 主要请求字段 | 普通响应 |
| --- | --- | --- |
| `/api/overview` | `paperText`，可选 `paperId`、`goal`、`goals` | `{overviewInfo, raw}` |
| `/api/summarize` | `paperText`，可选 `paperId`、`stream`、`goal`、`goals` | `{summary, raw}` |
| `/api/translate` | `text`，可选 `paperText`、`summary` | `{translation}` |
| `/api/explain` | `selectedText`、`paperText`，可选 `summary` | `{explanation}` |
| `/api/auto-highlight` | `pages: [{pageNumber, text}]`，页码从 1 开始 | `{highlights: [{pageNumber, text}]}` |
| `/api/discuss` | `question`、`paperText`，可选 `summary`、`history`、`selectionReference`、`contextType`、`taskInstruction`、`stream` | `{answer}` |
| `/api/discussion-title` | `question`，可选 `answer`、`paperTitle`、`selectionReference` | `{title}` |

概览、总结、解释和论文讨论要求去除首尾空白后的 `paperText` 至少 80 个字符。讨论设为 `contextType: "note"` 时使用笔记上下文，不受该最低长度限制；`history` 使用 `role`、`content` 消息对象数组。翻译的文本字段是 `text`，解释的文本字段是 `selectedText`。

### 按目标解析论文

概览和总结共用 LangGraph Agent，不再按固定顺序调用概览、逐点展开、润色和格式化。只需提供论文及最终目的：

```json
{"paperText":"<论文原文，至少80字符>","goal":"生成关键词及释义，并拆解方法，说明各环节如何衔接。","stream":true}
```

`goal` 为最多 8000 字符的自然语言目的。省略 `goals` 时，Agent 根据 `goal` 自主选择交付范围；也可通过 `goals: ["keywords", "method"]` 明确最终成果类别。这些类别不是执行步骤，可选值为 `metadata`（标题和基本信息）、`keywords`（关键词及释义）、`threeLine`（三行摘要）、`method`（方法概览、条目和结论）。无 `goal`/`goals` 时，`/api/summarize` 默认生成全部类别，`/api/overview` 默认生成前三类。空数组或未知类别返回 400。

Agent 自主选择读取或搜索原文、分项生成和修订。程序独立校验字段类型、目标完整性、关键词与释义对应关系、方法结构、公式分隔符、花括号、多字符下标和块公式间距；失败会作为工具结果反馈，供 Agent 修正。只有通过最终校验才能返回成功结果，模型轮数、工具调用与上下文预算以运行配置为准。原文按需读取，不再把整篇论文重复放入每次请求。

Agent 可以通过 `report_progress` 汇报简短的公开工作摘要：`phase`（当前阶段）、`completed`（根据工具反馈已完成的工作）、`next`（接下来要做的事）。不返回隐藏推理或原始思考文本。每次模型请求还会注入最新的 `round`、`maxRounds`、`roundsRemaining`、`toolCallsRemaining` 和 `maxToolCalls`；`roundsRemaining` 指本轮结束后的剩余模型轮数，进度工具也计入工具调用次数。

完整解析和单项刷新均使用 SSE。新论文的关键词、三行总结和方法拆解卡片初始隐藏，每个成果类别通过分项校验后通过 `section_complete` 事件单独显示；未完成的部分保持隐藏。Agent 的当前状态、剩余轮数及最近六条工作摘要集中在这三个结果区下方的单一进度面板。单项刷新只清空该区域，并保留其他结果。只有收到通过最终校验的完整结果才保存，后续失败时保留已展示的分项成果，其余区域恢复已保存内容。基本信息刷新只请求 `metadata`，保留关键词及已有总结。

返回字段保持现有阅读器结构；未请求的类别为默认空值，客户端只应合并所请求类别的字段。非流式 `raw` 含 `engine: "langgraph"`、实际 `goals`、调用次数、已读字符区间、工具执行摘要和 `validated: true`，不包含模型隐藏推理。校验保证结构及所列格式规则，内容准确性仍取决于原文质量与模型分析。

完整和方法任务使用 `summary` 模块；仅关键词使用 `keywords`；仅基本信息/三行摘要使用 `overview`。只提供自然语言目的时使用 `summary`，`/api/overview` 始终使用 `overview`。每次任务只使用该模块的模型、Think 与个性化提示词，不固定切换其他模块。需安装 `requirements-reading-agent.txt` 并使用支持原生工具调用的模型；可复用阅读 Agent 的独立 Python 环境和 `PAPER_LANTERN_AGENT_PYTHON`。

### 自动高亮

`POST /api/auto-highlight` 使用当前配置的 LLM，按最多 24,000 字符分批挑选重要原文，每批最多接受 6 处引文。输入的 `pages` 为非空数组，元素包含互不重复、从 1 开始的整数 `pageNumber` 和原文字符串 `text`；最多 1,000 页，分页文本合计需至少 80 字符、最多 500,000 字符。

请求示例：

```json
{
  "pages": [
    {
      "pageNumber": 1,
      "text": "We study memory-efficient training for large models. Our method reduces memory usage by forty percent while preserving accuracy. Experiments compare the method with three baselines."
    }
  ]
}
```

响应结构示例（具体引文由模型选择，也可能返回空数组）：

```json
{
  "highlights": [
    {
      "pageNumber": 1,
      "text": "Our method reduces memory usage by forty percent while preserving accuracy."
    }
  ]
}
```

服务端会剔除无法在对应页唯一定位的引文，允许空白、软连字符和兼容字符的差异。接口不返回矩形坐标，也不保存批注。阅读器会进一步精确定位 PDF 文本层，将结果转换为紫色高亮，合并已有批注后调用 `/api/library/paper` 保存；相同页的相同原文不重复添加。成功新增并保存后，阅读器将紫色标签改为“自动高亮”。

无效页码、文本格式、文字不足或超出长度限制返回 `400`；未配置 AI、调用失败或模型响应格式无效会返回错误响应，上游 HTTP 错误可能透传其状态码。没有合适或可唯一定位的引文时仍返回 `200` 和 `{"highlights":[]}`。

Research MCP 提供 `auto_highlight_paper`：必填 `id`，可选布尔参数 `save`，默认为 `true`。它直接读取库内 PDF，默认合并保存紫色高亮，`save: false` 仅预览但仍调用 LLM；无需打开阅读器或 HTTP 服务。MCP 返回包含相对矩形坐标的 `highlights`、原文 `quotes`、新增或预览组数 `addedCount`、重复数 `duplicateCount`、无法定位数 `unmatchedCount`，以及 `color: "purple"`、`colorMeaning: "自动高亮"`。该路径依赖 PyMuPDF，完整调用示例见 [Research MCP 自动高亮](../plugins/paper-lantern-research-mcp/README.md#automatic-highlights-v030)。

### 流式响应

`/api/discuss` 和 `/api/summarize` 支持 `stream: true`。客户端应读取 POST 响应流，按 SSE 空行分隔事件并解析 `data:` 行。

讨论逐段返回增量，最后发送 `[DONE]`：

论文讨论可传入当前文献的 `paperId`，通过 `paperIds: ["文献ID", ...]` 指定对话中加入的论文，空数组表示不查阅其他论文。笔记讨论也支持 `paperIds`。兼容旧客户端：论文讨论传入 `paperId` 但省略 `paperIds` 时使用文献库中的其他论文。

流中可能先返回 `{"status":"正在查阅…"}` 进度事件；这些事件不是回答内容。主模型接收指定论文的编号和摘要，可通过结构化决策发起最多 4 轮、每轮最多 4 个独立论文问答，完成后才返回 `delta`。流开始后的错误通过 `{"error":"错误说明"}` 返回。非流式请求等待协作结束后返回最终 `answer`。

`POST /api/discussion/paper-summary` 接收 `{"paperId":"文献ID"}`，返回 `{paper}`。已有完整三行摘要时直接复用，否则读取文本缓存或用 PyMuPDF 提取 PDF，通过一次 LLM 调用生成三行摘要并合并保存到元数据。讨论消息支持可选字段 `papers: [{id, title, authors}]`（每条最多12篇），保存、同步、重载时保留。

```text
data: {"delta":"回答片段"}

data: [DONE]
```

总结返回 `{"stage":"agent_progress","summary":{"detail":"正在读取论文原文…","tool":"read_paper"}}` 等进度事件。某部分通过分项校验时发送 `{"stage":"section_complete","summary":{"section":"keywords","result":{"keywords":["..."],"keywordExplanations":{"...":"..."}}}}`，`section` 可为 `metadata`、`keywords`、`threeLine` 或 `method`，`result` 只包含该部分的字段；相同内容不会重复发送，修订后再次通过校验则发送更新。不要求固定的完成顺序，未通过校验的草稿不会发送。通过全量最终校验后返回 `{"stage":"complete","summary":{...}}`，客户端此时再保存完整结果。发生流内错误时返回 `stage: "error"`，详情位于 `summary.detail`；总结流不使用讨论的 `[DONE]` 结束标记。

## 设置与同步

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/settings` | 返回公开配置 `{ai, sync}`；密钥与密码仅返回是否存在及尾部标识 |
| POST | `/api/settings` | 保存 `{ai, sync}`，返回 `{settings, sync}` |
| POST | `/api/settings/test-ai` | 使用 `{ai: {...}}` 测试 AI 配置，支持 `id`、`baseUrl`、`model`、`apiKey`、`thinkMode`；提供 `id` 时从对应组补全配置，否则使用当前组 |
| POST | `/api/settings/models` | 使用 `{ai: {id, baseUrl, apiKey}}` 读取对应接口的可用模型，返回 `{models: ["模型 ID", ...]}`；不保存配置 |
| GET | `/api/cloud-sync` | 获取同步配置与状态 |
| GET | `/api/cloud-sync/progress` | 获取同步进度 |
| POST | `/api/cloud-sync/config` | 保存同步字段，返回公开同步状态 |
| POST | `/api/cloud-sync` | `action: "sync"` 执行同步，`action: "cancel"` 请求停止 |

AI 设置示例：

```json
{"ai":{"baseUrl":"https://api.example.com/v1","model":"your-model","apiKey":"your-api-key","thinkMode":false}}
```

多组模型和 API 配置示例：

```json
{
  "ai": {
    "activeProfileId": "reading",
    "profiles": [
      {"id": "reading", "name": "日常阅读", "baseUrl": "https://api.example.com/v1", "model": "fast-model", "apiKey": "key-one"},
      {"id": "research", "name": "深度分析", "baseUrl": "https://other.example.com/v1", "model": "reasoning-model", "apiKey": "key-two"}
    ],
    "modules": {
      "summary": {"profileId": "research", "thinkMode": true, "customPrompt": "优先解释实验依据，保留关键公式。"},
      "translate": {"profileId": "reading", "thinkMode": false},
      "discuss": {"profileId": "", "thinkMode": true}
    }
  }
}
```

`profiles` 为完整配置列表，省略已有组即删除该组，列表至少包含一组，`id` 必须唯一；新组可省略 `id`，由服务端生成。密钥省略或留空只会保留相同 ID 的密钥，新 ID 不继承其他组的密钥。仅切换时可提交 `{"ai":{"activeProfileId":"research"}}`。GET 返回每组的 `hasApiKey` 和 `apiKeyTail`，不返回密钥；顶层 `ai.baseUrl`、`model`、`thinkMode` 等字段继续反映当前组，旧版单组写入更新当前组。

测试指定组可提交 `{"ai":{"id":"research"}}`，也可同时传入表单中尚未保存的字段。测试不会修改已保存配置；未知 ID 没有可复用的已存密钥，需显式提供 `apiKey`。

读取模型列表使用同样的 `id`、`baseUrl`、`apiKey` 补全规则，向兼容 OpenAI 的 `/models` 接口发送 GET；完整 `/chat/completions` 地址也能转换为对应的 `/models` 地址。模型 ID 去重后排序返回。密钥留空复用同 ID 的已存密钥，新 ID 不继承默认密钥；无密钥的本地接口也可读取。接口未实现模型列表时仍可手动配置模型 ID。

`ai.modules` 支持部分更新，各模块包含 `profileId`（空字符串表示跟随 `activeProfileId`）和独立的 `thinkMode`。模块 ID 为 `overview`、`summary`、`keywords`、`translate`、`explain`、`discuss`、`research`、`readingAgent`、`discussionTitle` 和 `autoHighlight`。GET 另返回 `ai.moduleDefinitions`，包含模块 ID、名称和说明。普通请求、流式请求和 MCP 自动高亮均使用对应模块设置；可选的[阅读机器人](reading-agent.md)使用 `readingAgent` 配置。旧版 profile 上的 `thinkMode` 仅用于兼容和初始化模块默认值；模块设置优先生效。

各模块还包含 `customPrompt` 字符串，默认 `""`。保存时省略该字段会保留已有提示词，传空字符串会清除；非字符串返回 400。提示词作为模块系统指令的补充，应用于后续普通和流式请求，保留默认任务及输出格式要求，不随接口切换或删除而清除。例如仅更新翻译提示词可提交 `{"ai":{"modules":{"translate":{"customPrompt":"保留专业术语的英文。"}}}}`。已有分析不会自动重新生成；关键词模块有非空提示词时跳过通用解释缓存，避免复用或覆盖不同要求的结果。

`/api/settings` 中 `sync` 的字段包括 `provider`（`local` 或 `webdav`）、`localDir`、`webdavUrl`、`username`、`password`、`autoSync`。本地同步示例：

```json
{"sync":{"provider":"local","localDir":"E:\\paperlantern-sync","autoSync":true}}
```

同步执行请求会等待同步结果；客户端可从另一个请求轮询进度或发送取消请求。

同步结果中的 `filesDownloaded` / `filesUploaded` 按本次实际成功的文件读取 / 写入次数计数，包含文献文件、库清单、同步索引及收尾修复；旧库索引迁移中的重复读取也分别计数，不包含失败请求或 WebDAV 建目录请求。`downloaded` / `uploaded` 仅统计 PDF 的成功传输次数。进度响应也包含这些累计值，`current` / `total` 和 `filesToDownload` / `filesToUpload` 则表示当前阶段的进度与计划，不是整次同步的最终统计。

内容未变化时不重写批注、讨论及其哈希状态，也不重复上传清单和索引；无变更同步通常仍需读取远端清单与索引，但上传数为 0。收尾阶段仅补传规范化或分类镜像后实际变化的文件，不再整篇重传 PDF。

直接调用 `/api/cloud-sync/config` 时，上述同步字段放在请求顶层，自动同步开关使用 `autoPush`，而非 `/api/settings` 中的 `sync.autoSync`。

## 引用与链接预览

| 方法 | 路径 | 请求与响应 |
| --- | --- | --- |
| POST | `/api/citation` | 接受 `paperId` 或 `title`，可选 `authors`、`institutions`、`venue`、`publishedDate` / `year`、`doi`、`paperText`、`localOnly`；返回 `{doi, candidates}` |
| POST | `/api/citation/apply` | 使用 `{paperId, candidate}` 应用候选元数据，`candidate.title` 必填；返回 `{paper, tree, sync}` |
| POST | `/api/link-preview` | 使用 `{url}` 获取 `{preview}`；预览失败时返回空对象 |

引用查询默认可能访问 Crossref；`localOnly: true` 根据当前元数据生成引用结果。候选格式由查询响应提供，可直接选择候选提交给应用接口。

MCP 工具名称、参数与调用示例见 [Research MCP 文档](../plugins/paper-lantern-research-mcp/README.md)，不应直接作为 HTTP 路径调用。

## 文献库阅读助手

`POST /api/reading-agent/jobs` 接收 `{task, hashes?, categoryIds?, requestId?}`，返回 HTTP 202 `{job}`。`task` 为 1–8000 字符；文章及分类数组分别最多 200 项，重复 ID 去重，显式空 `hashes` 被拒绝。文章与分类条件取交集，分类包含子分类。文献库路径由服务端确定，不接受客户端提供的路径或模型密钥。`requestId` 是可选的 32 位小写十六进制串，同一 ID 和参数重复提交返回同一任务；不同参数复用 ID 或创建第二个活动任务返回 409。

追问向同一接口提交 `{jobId, task, requestId, hashes?, categoryIds?}`。`jobId` 为已有对话，`requestId` 必须是新生成的 32 位小写十六进制串；当前轮须已结束。追问保留对话 ID、标题及此前全部问答，`attempt` 递增，开始新的检索预算和检查点；不传范围时沿用上一轮，显式提供范围则替换。相同请求重试不会增加轮次或再次启动运行器。完整 `job` 含此前各轮的 `conversation`、当前 `turnId` 和事件起点 `eventAfter`；事件连接使用 `after >= eventAfter`，避免重放前面轮次的进度。

新网页任务由通用 Agent 选择查询、原文调研或操作规划工具，内部设置 `agentVersion: general-v1`，不接受客户端指定该字段。写工具不会直接暴露给模型执行；计划生成后任务进入 `awaiting_approval`，可继续追问调整方案，新轮次会撤销旧的待确认计划。旧研究任务和独立 CLI 保持原行为。

通用 Agent 会保留已读对象、摘要状态及查询分页进度，对同一轮的重复只读请求复用缓存。接近预算上限或重复收集而不再取得新资料时转入计划整理，预留最多 4 次模型调用，不再查询新资料；原返回结果仍可分页回看。旧版预算耗尽检查点可一次性迁移到这一整理阶段。进度事件 `tool_cache_hit`、`planning_finalization_started`、`planning_recovered` 分别表示复用结果、开始整理及旧任务恢复；`model_started.contextChars` 记录本次模型请求大小。

| 接口 | 返回与行为 |
| --- | --- |
| `GET /api/reading-agent/jobs` | `{jobs, libraryKey}`，当前库未删除的对话摘要，按更新时间降序，不含完整结果 |
| `GET /api/reading-agent/jobs/status?jobId=...` | `{job}`，含完整报告及证据 |
| `GET /api/reading-agent/jobs/events?jobId=...&after=0` | SSE，先发当前 `{job}`，随后重放 `seq > after` 的事件，再发送新事件；终态发完整 `{job}` 和 `[DONE]` |
| `POST /api/reading-agent/jobs/cancel` | `{jobId}` → `{job}`，请求停止并保留检查点 |
| `POST /api/reading-agent/jobs/resume` | `{jobId}` → `{job}`，只允许 failed/cancelled/interrupted，attempt 递增并继续原预算；已取消的待确认计划返回 409，须追问生成新计划 |
| `POST /api/reading-agent/jobs/save` | `{jobId, turnId?, title?, categoryIds?}` → `{job, note, tree, sync}`，默认保存当前轮，指定 turnId 可保存之前的回答；按轮次幂等，不覆盖其他轮的笔记；标题 1–200 字符，分类最多 20 个且须已存在 |
| `POST /api/reading-agent/jobs/rename` | `{jobId, title}` → `{job}`，手动重命名对话，标题 1–120 字符，不改变 task |
| `POST /api/reading-agent/jobs/title` | `{jobId, title, expectedRevision}` → `{job}`，仅在仍为临时标题且版本匹配时应用自动标题，否则返回当前标题 |
| `POST /api/reading-agent/jobs/delete` | `{jobId}` → `{deleted, jobs}`，标记删除；运行中任务同时停止，已保存笔记保留，后续 status/events/resume 访问返回 404 |
| `POST /api/reading-agent/jobs/plan/preview` | `{jobId, planId}` → `{plan, job, tree}`，内存模拟全部操作，生成不可变预览及 `digest`，不修改文献库 |
| `POST /api/reading-agent/jobs/plan/approve` | `{jobId, planId, digest}` → `{plan, job, tree}`，匹配预览、当前轮次及库版本后执行，恢复后台任务展示回执；已完成计划重复提交不重做 |
| `POST /api/reading-agent/jobs/plan/cancel` | `{jobId, planId}` → `{plan, job, tree}`，取消待确认计划及对应等待任务 |
| `POST /api/reading-agent/jobs/plan/retry` | `{jobId, planId}` → `{plan, job, tree}`，从 failed/stale/executing 生成新版本，只预览剩余步骤，必须再次确认 |

任务含 `id/task/scope/status/attempt/createdAt/updatedAt/error/noteId/result`；时间为 Unix 秒。状态为 queued、running、cancelling、completed、failed、cancelled、interrupted、awaiting_approval。等待确认会结束本次 SSE，不占活动运行名额，确认后可重连。`result.kind` 为 research、library 或 plan；调研结果含 `report/claims/evidence/verification/readPaperIds` 和调用计数，计划含 `planId`，操作结果含 `execution` 回执。每条 claim 包含 `claimId/statement/kind/supports`，支持证据包含原样引文、文章和片段 ID、sourceVersion、页码、字符位置。核验只建立来源可追溯性，不证明结论语义正确。

报告增量通过 `{seq, agent:{type:"report_started", streamId, claims}}` 开始，随后发送同一 `streamId` 的 `report_delta` 事件，`delta` 为追加的文本。仅最终回答进入报告区：允许工具调用的轮次先缓存正文，完整响应确认没有 `tool_calls` 后再发布；工具轮次的中间说明仅用于进度状态，不发送报告增量。明确禁止工具调用的最终输出轮次实时发布增量。`report_reset` 清除当前草稿：含 streamId 时仅清除对应版本，不含时清除当前版本。草稿不是已完成报告，最终仍以终态 `job.result.report` 为准；reasoning_content 和工具参数不作为报告增量发送。刷新后没有本地草稿时应从本轮 `eventAfter` 重放事件，已有草稿的连接重连使用最后收到的 seq，并忽略重复 seq。

`plan` 含 `id/jobId/turnId/version/state/proposal/preview/revision/digest/results`；状态为 draft、awaiting_approval、executing、completed、failed、stale、cancelled、superseded。`proposal` 为 `{summary, operations:[{id, tool, arguments, reason?}]}`，每份最多 100 步、200,000 字符。参数中的 `{"ref":"earlierOp.categoryId"}` 可引用前一步返回值（亦支持 flagId、noteId），禁止前向引用。预览由服务端验证受控写能力和 MCP 参数，返回每步 `changes` 的修改前/后内容。确认请求不能携带新操作，错误摘要或库版本变化返回 409；库版本变化时计划标为 stale。计划 ID 仅在绑定对话及文献库内有效。

执行回执逐步持久化，首个失败停止后续步骤，可能已写入的失败步骤记录 `possiblePartialWrite`，不做全计划回滚。retry 跳过已完成步骤，将其引用解析为真实 ID，生成新 ID 和版本并重新校验当前库；不自动执行。同步错误保存为 `plan.syncError`，不把已完成操作改为待重试。计划、通用检查点、研究检查点分别保存，刷新与进程重启不绕过确认。

对话另含 `title/titleSource/titleRevision`。`titleSource` 为 provisional、generated 或 manual；`titleRevision` 每次有效重命名递增。自动生成使用已有 `/api/discussion-title`，再以版本条件写入，防止覆盖用户编辑。旧数据库自动增加标题和删除标记字段，原 task、结果、笔记关联与检查点保持兼容。删除标记不作为物理清除研究资料的接口。

检索预算结束或证据工作集接近上下文预算后，进入证据整理阶段，最多额外请求模型 6 次，`record_claim` 和本地回看工具 `get_read_evidence` 合计最多调用 12 次，不再开放新增检索。`modelCalls/toolCalls` 是两个阶段的合计，`finalizationCalls/finalizationToolCalls` 单列整理阶段用量。完整原文保留在检查点，模型仅接收有大小限制的相关片段、结论及索引；本地回看只访问当前任务已读原文，不新增文献。两个阶段的预算都随检查点恢复；旧版卡在校验节点或证据上下文超限的任务可在来源复核后继续。进度事件 `finalization_started` 的 `reason: "context_budget"` 表示因资料预算转入整理；`context_compacted` 含可见/归档片段数，`model_started` 含请求 `contextChars` 和本地字符预算 `contextBudget`。

`jobs/save` 仅将报告正文写入笔记，不附加证据与原文、引文片段或核验信息；报告中的证据编号统一转换为 `[C1](hash:文章ID)` 等内部链接，链接文字保留证据编号，后台证据和来源校验仍保留。未指定 `title` 时，从报告 Markdown 标题提取笔记标题，无标题则使用对话标题或该轮任务。打开报告笔记也调用此接口校验后再导航：已有笔记返回当前内容，缺失（含归档或物理目录丢失）则校验报告来源后新建笔记并更新该轮 `noteId`。重建不恢复或覆盖回收站的旧笔记，重复请求返回同一份重建结果；重新创建后才触发自动同步。

SSE 每条为 `data: <JSON>`。持久化事件含单调递增 `seq`，进度含 `{agent:{type,...}}` 或 `{jobStatus}`；`{heartbeat:true}` 不含游标。客户端以最后收到的 seq 重连，不能把 seq 当事件数量。断开 SSE 不取消任务，取消必须显式 POST。单库一次一个活动任务；进程失联约 30 秒转为 interrupted，可从 LangGraph SQLite 检查点恢复。API 隔离当前库，其他库的 ID 返回 404。无效参数 400，状态冲突 409。

任务状态与索引存于项目 `.cache/reading-agent/<库路径摘要>/`，不写入或同步到文献库。首次保存前重新校验源文件摘要，源文献变化会拒绝保存；重复保存保留已有笔记编辑。

旧接口 `POST /api/reading-agent/run` 保留兼容，接收 `{task, hashes?, categoryIds?}`，返回连接绑定的 SSE（`status/agent/heartbeat/report/error`，最后 `[DONE]`）；断开会结束其运行器，没有任务历史或检查点。新前端使用 jobs 接口。
