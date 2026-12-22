# Agent Runtime 审查说明（P0 + M1/M3 增强）

> 对应 DESIGN §5.1 / §5.3 / §5.5 / §5.7 / §5.9：Pydantic AI 单规则 Agent 内核、Docling 文档适配器与内置回退、OpenTelemetry spans 导出、多合同预算余量实测。  
> 代码入口：[`src/clauselens/runtime/agent.py`](../src/clauselens/runtime/agent.py)、[`src/clauselens/document/docling_adapter.py`](../src/clauselens/document/docling_adapter.py)、[`src/clauselens/runtime/observability.py`](../src/clauselens/runtime/observability.py)  
> 离线夹具：[`evals/fixtures/agent_trajectories.py`](../evals/fixtures/agent_trajectories.py)

## 1. 这次补了什么

| 项目 | 落地位置 | 说明 |
| --- | --- | --- |
| Pydantic AI 单规则 Agent | `runtime/agent.py::build_rule_agent` | 每条规则独立 `Agent[RuleDeps, RuleAck]`，`instructions` 只放可信 Playbook 字段与 canary；输出 `RuleAck` 不承载结论 |
| 5 个工具 | `runtime/agent.py` | `list_outline` / `get_clause` / `search_clauses` / `quote_clause` / `record_finding`；通过 `@agent.tool(retries=tool_retries_per_tool)` 注册 |
| 证据句柄 | `EvidenceRegistry` + `quote_clause` | 句柄 `ev_<8hex>` 绑定 rule/clause/offset，跨规则挪用与伪造句柄被 `ModelRetry` 拒绝 |
| 唯一写入口 | `record_finding` | 业务不变量在工具内校验：`supports` 与负向证据互不替代、缺失结论覆盖候选集、数值 verdict 由代码计算并覆盖、`prohibition-ok` 禁止支持性句柄、`needs_human` 只允许 3 个语义原因码 |
| 负向证据 | `_build_negative_evidence` | 确定性查询族预置候选集；`get_clause` / `search_clauses` 命中的条款只增不减；模型须逐一提交排除理由；高风险规则 `fullScan=true` 并列出全部可扫描叶节点 |
| FTS5 检索 | `FTS5ClauseIndex` | SQLite FTS5（`unicode61`）+ jieba 搜索模式分词，`bm25()` 排序；返回 `clauseId / heading / score / snippet / span / page` |
| 预算 | `runtime/budget.py` + Runtime 循环 | 逐规则请求数 / 成功工具数 / 工具尝试数 / 重试反馈数 / 墙钟超时 + 全局请求数 / 成本账本 |
| 运行时降级 | `run_agent_review` | `verifier_rejected`、`budget_exhausted`、`insufficient_evidence`、`manual_only` 均由 Runtime 写入；模型无法伪造运行时原因码 |
| 消息与工件 | `cli.py`、`scripts/run_offline_agent_fixture.py` | `review --mode agent` 写出与确定性模式同构的工件；`--save-messages` 落盘 Pydantic AI `messages.json` |
| 接入面 | `cli.py` / `api.py` / `ReviewModal.tsx` | CLI：`clauselens review ... --mode agent`；API：`POST /api/reviews` 表单 `mode=agent`；Web 审查弹窗「审查引擎」开关可选离线确定性（默认）或 AI Agent 运行时（失败可一键切回离线重试） |
| 配置 | `configs/models.yaml`、`runtime/models.py` | 模型标识、模型参数、预算集中配置；`infer_model` 由 Pydantic AI 解析 provider；`openai` extra 已加入依赖 |
| Docling 文档适配器（M1） | `document/docling_adapter.py`、`document/parser.py` | `auto` 默认对 PDF/DOCX 用 Docling（`DoclingDocument` → canonicalText / 条款树 / `offsetMap` / bbox），中文标题正则覆盖 Docling 层级；失败回退 PyMuPDF/python-docx 并写 warning；`--parser auto\|docling\|builtin`；`docling.json` 保存 Docling 原文档 |
| OTel 追踪（M3） | `runtime/observability.py`、`agent.py`、`cli.py`、`api.py` | 每条规则 Agent 设置 Pydantic AI `InstrumentationSettings`（`include_content=False` 默认）；根/规则 span + `invoke_agent` / `chat` / `execute_tool` / harness `guardrail.*`；CLI 写 `spans.json`，`run_meta.tracing` 记录元数据；OTLP 仅显式开启并打印隐私警告 |
| 多合同预算验证 | `samples/vendor-purchase-agreement.txt`、`samples/saas-subscription-agreement.txt` | OpenCode Go 真实模型在 3 份合同（8 / 13 / 15 叶子条款）上各跑 1 次，均 10/10 规则模型终态、0 重试、`exitCode=0`；余量见 §3.3 |

## 2. 关键不变量与测试映射

全部测试位于 [`tests/test_agent_runtime.py`](../tests/test_agent_runtime.py)（23 项）与 [`tests/test_cli.py`](../tests/test_cli.py) / [`tests/test_api.py`](../tests/test_api.py) 的 Agent 用例；测试套件通过 autouse fixture 把 `ALLOW_MODEL_REQUESTS` 置为 `False`，`FunctionModel` 不受影响。

| 不变量 | 测试 |
| --- | --- |
| 仅暴露 5 个工具，未知工具不执行 | `test_all_ten_rules_closed_by_pydantic_ai_agent`、`test_unknown_tool_is_not_executed_and_only_five_tools_are_exposed` |
| 10 条规则全部经 Agent 闭合，结果与确定性引擎一致 | `test_all_ten_rules_closed_by_pydantic_ai_agent` |
| 引文被拒 → `ModelRetry` → 重试成功 | `test_quote_rejected_then_retry_success` |
| 工具重试耗尽 → Runtime `needs_human(verifier_rejected)` | `test_tool_retry_exhaustion_becomes_needs_human_verifier_rejected` |
| 工具尝试 / 重试反馈 / 请求数 / 全局账本 / 墙钟预算 → `budget_exhausted` + `exitCode=3` | 5 个预算测试（`test_tool_attempt_budget_exhausted` 等） |
| 只输出 `RuleAck` 而未写 finding → Runtime `needs_human(insufficient_evidence)` | `test_agent_ack_without_record_finding_falls_back_to_runtime` |
| provider 超时 / 网络失败 → `incomplete=true`、`exitCode=1`、`model_error_rules>0`；CLI 报「Agent 审查失败」；API 返回 502 且不落库 | `test_provider_timeout_is_not_success_and_marks_exit_1`、`test_agent_review_cli_reports_provider_failure_as_failure`、`test_agent_mode_provider_failure_returns_502_without_creating_contract` |
| `.env` 本地密钥加载（空值忽略、已有环境变量优先） | `test_load_local_env_reads_dotenv_and_respects_existing_values` |
| OpenCode Go Base URL 规范化与 `x-opencode-session` / `User-Agent` 请求头 | `test_opencode_go_model_resolution_sets_required_headers` |
| Docling JSON 映射、中文标题层级修正、表格/列表、furniture、orphan、bbox、offsetMap、不伪造页码、覆盖不变量 | `tests/test_docling_adapter.py::test_docling_adapter_*` |
| 解析引擎 `auto/docling/builtin`、Docling 失败回退 warning、`docling_failed` / `docling_unavailable` | `test_auto_engine_uses_docling_when_available_and_falls_back_on_failure`、`test_explicit_docling_engine_reports_unavailable`、`test_resolve_parser_engine_reads_env_and_rejects_unknown` |
| 真实 Docling DOCX / 可选 PDF round-trip | `test_live_docling_docx_roundtrip_when_installed`、`test_live_docling_pdf_roundtrip_with_models`（`CLAUSELENS_TEST_DOCLING_PDF=1`） |
| OTel 配置矩阵、禁用 no-op、Pydantic AI spans 层级/usage 属性/内容脱敏、guardrail 决策 span、OTLP 隐私警告与转发、CLI spans.json/none | `tests/test_observability.py`（8 项） |
| `missing` 无负向证据被拒；`prohibition-ok` 无负向证据被拒 / 禁止 `missing` | `test_missing_negative_evidence_is_rejected_then_corrected`、`test_prohibition_ok_requires_negative_evidence_and_rejects_supports`、`test_prohibition_missing_is_rejected` |
| 数值 verdict 由代码计算，模型谎报被覆盖；缺 numeric / 单位错误被拒 | `test_numeric_verdict_is_computed_by_code_not_model`、`test_numeric_observation_required_and_unit_checked` |
| 模型伪造 `budget_exhausted` 被 schema 拒绝；语义原因码可写 | `test_model_cannot_forge_runtime_reason_code_and_may_use_semantic_code` |
| 合同数据经 `framing.wrap` 包裹，注入标签被转义；instructions 不含合同正文 | `test_contract_text_is_framed_and_injection_stays_data` |
| 跨规则句柄、伪造句柄被拒 | `test_handle_cannot_be_used_across_rules_or_invented` |
| `manual_only` 不启动 Agent，直接 Runtime 终结 | `test_manual_only_rule_is_finalized_without_model_call` |
| 搜索 / 分段读取工具返回已包裹数据并维护候选集 | `test_search_clauses_and_get_clause_are_framed_and_tracked` |
| CLI Agent 工件（`run_meta` / `messages.json` / replay 字节一致）与 API `mode=agent` | `test_agent_review_cli_uses_runtime_and_writes_messages`、`test_agent_mode_review_endpoint` |

离线夹具工件已生成在 `runs/agent-fixture-0001/`（gitignore，本地可直接打开 `report.html`、`messages.json`、`run_meta.json`）；重新生成：

```powershell
$env:PYTHONPATH = "src;."
.venv\Scripts\python.exe scripts\run_offline_agent_fixture.py runs\agent-fixture-0001
```

## 3. 真实模型实跑状态

已通过 **OpenCode Go** 在 3 份示例合同上完成真实模型实跑：`runs/agent-live-0003/`（软件开发与技术服务）、`runs/agent-live-0004-vendor/`（设备与软件采购）、`runs/agent-live-0005-saas/`（SaaS 订阅）。

### 3.1 配置

项目根目录 `.env`（已 gitignore）支持：

```text
OPENAI_API_KEY=oc_sk_...                                  # OpenCode Console API key
OPENAI_BASE_URL=https://opencode.ai/inference/go/openai/v1
CLAUSELENS_MODEL=openai-chat:deepseek-v4.1-flash
```

- Go 网关必须带 `x-opencode-session`（缺失会返回 HTTP 400 `MissingSessionID`）。`runtime/models.py` 对 `opencode.ai/inference/...` 的 OpenAI 兼容路径改用 `AsyncOpenAI(default_headers={...})` + `OpenAIProvider(openai_client=...)` + `OpenAIChatModel`，自动补齐 `x-opencode-session: ses_...` 和 `User-Agent: ClauseLens/0.4.1`；Console 给的 `https://opencode.ai/inference/go` 会自动规范化为 `/go/openai/v1`。
- OpenCode TUI 的 `/connect` 凭证保存在 OpenCode 自己的 SQLite 库中，不会自动传入本项目；需要把 Console 的 `oc_sk_...` Key 填进项目 `.env`。

### 3.2 实跑记录（含失败复盘）

| 运行 | 结果 | 证据 |
| --- | --- | --- |
| `runs/agent-live-0001` | ❌ 10/10 规则 `ModelTimeoutError` | `.env` 只有 `oc_sk_...` 而没有 `OPENAI_BASE_URL`，项目按默认直连 `api.openai.com`（本机连接超时）。`model_requests=0`、153 秒；旧版 CLI 误报「完成」且退出码 0 → 已修复为 `exitCode=1`、`incomplete=true`、红色失败输出、API 502 |
| `runs/agent-live-0002` | ⚠️ 首次 OpenCode Go：7/10 模型闭合，3 条 Runtime 降级 | ① `no-full-prepayment`：`ToolRetriesExceeded(validation_error)`（`negative.note` 超 300 字 + 长 JSON 截断）；② `unilateral-termination`：`UsageLimitExceeded(tool_calls_limit=10)`；③ `confidentiality-term`：`IncompleteToolCall(max_tokens=1600)`。修复：移除无用的 `negative.note` 字段、Prompt 明确只填 `clause_id`+一句话 reason 并控制工具次数、`max_tokens` 1600→4096、每规则预算调为 8 次请求 / 14 次成功工具调用 / 24 次尝试；`IncompleteToolCall` 归 `verifier_rejected`；Go 跳过不可执行的 `cost_limit` |
| `runs/agent-live-0003` | ✅ 真实模型成功（软件开发，15 叶子条款） | `deepseek-v4.1-flash` @ OpenCode Go；10/10 规则模型终态（`createdBy=model`），0 `needs_human`；5 `ok` / 4 `violated` / 1 `missing`；5 项风险（2 高 / 2 中 / 1 低），评分 88；`model_requests=44`、`tool_attempts=54`、输入 199,575 / 输出 10,537 tokens、124.7 秒、`exitCode=0`；`messages.json` 10 条规则共 98 条消息；证据偏移 0 失配；replay 字节级一致（该次早于 spans 上线，无 `spans.json` / `parser` 字段） |
| `runs/agent-live-0004-vendor` | ✅ 真实模型成功（采购，8 叶子条款） | 10/10 规则模型终态，0 `needs_human`；4 `violated` / 5 `ok` / 1 `missing`；5 项风险，评分 88（模型判定 6.2 定制模块归甲方，故 `ip-ownership=ok`，与确定性引擎的 6 项风险略有差异）；`model_requests=43`、`tool_attempts=43`、输入 164,355 / 输出 6,767 tokens、96.0 秒、`exitCode=0`；`spans.json` 108 spans（1 parse + 1 review + 10 rule + 10 invoke_agent + 43 chat + 43 execute_tool）；证据 0 失配；replay 字节级一致 |
| `runs/agent-live-0005-saas` | ✅ 真实模型成功（SaaS 订阅，13 叶子条款） | 10/10 规则模型终态，0 `needs_human`；2 `violated` / 7 `ok` / 1 `missing`；3 项风险，评分 88；`model_requests=43`、`tool_attempts=49`、输入 175,034 / 输出 8,882 tokens、118.2 秒、`exitCode=0`；`spans.json` 114 spans；证据 0 失配；replay 字节级一致 |

复现命令（`.env` 已配置时直接运行；TXT 示例走内置解析器）：

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe -m clauselens review samples\software-development-service.txt --mode agent --out runs\agent-live-0003 --save-messages
.venv\Scripts\python.exe -m clauselens review samples\vendor-purchase-agreement.txt --mode agent --out runs\agent-live-0004-vendor --save-messages
.venv\Scripts\python.exe -m clauselens review samples\saas-subscription-agreement.txt --mode agent --out runs\agent-live-0005-saas --save-messages
```

> Go 订阅内模型不由 `genai-prices` 定价，因此 `estimated_cost_usd=0.0`（真实额度看 OpenCode Console 的 Go usage），`cost_limit` 对 Go 路径不启用，由请求预算与 Go allowance 控制。

### 3.3 预算余量（3 份合同 × 1 次）

预算配置在实跑后**未再调大**（`configs/models.yaml`：`maxLlmCallsPerRule: 8`、`maxToolCallsPerRule: 14`、`maxToolAttemptsTotal: 24`、`maxRetryFeedbackTotal: 8`、`maxLlmCallsTotal: 80`、`max_tokens: 4096`、`maxWallTimeSecondsPerRule: 90`）。

| 合同（叶子条款数） | 模型请求合计 / 80 | 单规则峰值请求 / 8 | 单规则峰值工具调用 / 14 | 单规则峰值工具尝试 / 24 | 重试反馈 | Runtime 降级 | `exitCode` | `spans.json` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 软件开发（15） | 44 | 6 | 9 | 9 | 0 | 0 | 0 | （该次无） |
| 采购（8） | 43 | 5 | 6 | 6 | 0 | 0 | 0 | 108 |
| SaaS 订阅（13） | 43 | 5 | 7 | 7 | 0 | 0 | 0 | 114 |

观察：3 份合同的总请求都在 43–44 次（约为全局 80 次预算的 55%）；单规则峰值 5–6 次请求（预算 8，余量 2–3 次），峰值 6–9 次工具调用（上限 14，余量 5–8 次）。预算对这三份合同足够；但样本量仍小，不能据此推算超长合同或多次重试场景。

## 4. M1/M3 增强：Docling 与 OTel

### 4.1 Docling 适配器与回退

- 依赖：`pyproject.toml` 可选 extra `[docling]`（`docling>=2.159,<3`）；未安装时 `auto` 直接走内置解析器（仅 PDF/DOCX 尝试 Docling，TXT/MD 始终内置）。
- 解析配置：`do_ocr=False`（v1 不启用 OCR，扫描页仍被密度守卫拒绝）、`do_table_structure=True`、`HeadingHierarchyOptions(enabled=True)`；转换器在进程内缓存并加锁，避免每次调用重载模型。
- 适配映射（`parse_docling_document` 纯函数，可直接用 fake Docling JSON 测试）：
  - 按 `body` 树阅读顺序遍历 `groups/texts/tables`（跳过 `furniture` / `content_layer=furniture` / `page_header` / `page_footer`）；未挂在 `body` 树上的正文 item 也按原序补回，避免丢文本导致假 `missing`。
  - 文本/标题/表格行统一走 `normalize_text`；表格按 `table_cells` 的行列偏移展开为 `" | "` 行；列表 group 跟随父节点顺序展开。
  - 标题识别：中文「第X条 / 第X章」正则优先（覆盖 Docling 对中文标题的层级误判，`level=2` 的「第二条」会被修正为 1），其次英文 `Article/Clause/Section N`，最后 Docling `section_header` 的 `level`；非标题的独立编号段落不会拆成叶节点。
  - `ClauseNode` 新增 `own_start/own_end/kind`；`docling_refs` 指向 `#/texts/N` / `#/tables/N`；`page_start` 来自 `prov.page_no`，bbox 按 `coord_origin`（BOTTOMLEFT 翻转 / TOPLEFT 保留）归一化到 0–1；DOCX 无 `prov` 时页码与 bbox 保持 `None`，不伪造页码。
  - `docling.json`：`provider="docling"`、`doclingVersion`、`adapterVersion`、`canonicalText`、`offsetMap`（`start/end/doclingRef/label/page/bbox`）、完整 `doclingDocument`、`config`、`warnings`；`clause_tree.json` 增加 `parserEngine/parserVersion`；`run_meta.parser` 记录 engine/version/sourceFormat/pageCount/clauseCount/leafCount/warnings。
  - 回退：`auto` 下 Docling 抛错或被 `DocumentRejected` 时继续用内置解析器，成功后在 `warnings` 写入「Docling 解析未采用，已回退内置解析器：…」；显式 `--parser docling` 不静默回退，分别返回 `docling_unavailable` / `docling_failed` / 原拒绝码（CLI 退出码 2）。
- 验证：
  - 离线 fake JSON 测试（`tests/test_docling_adapter.py`）覆盖映射与不变量；
  - 真实 Docling DOCX round-trip（测试默认运行，不依赖模型权重）通过；
  - 真实 Docling PDF（`CLAUSELENS_TEST_DOCLING_PDF=1`，本机已缓存模型）通过：`runs/parser-pdf-docling-0001/` 为用 reportlab 中文 PDF 跑 `review`（自动 Docling）→ `run_meta.parser.engine=docling`、`docling.json` 含 `DoclingDocument`/30 条 offsetMap、8 个条款、`replay` 通过；同一次真实模型流程的 TXT 输出 6 风险/82 分，与 PDF 一致。
  - 已知边界：首次 PDF 解析加载 Docling 版面/表格模型（本机 CPU 约 30–60 秒，同进程后续约 2 秒；模型首次下载需可访问 Hugging Face，可设 `HF_ENDPOINT=https://hf-mirror.com`）；若 Docling 把一整份合同合并成一个文本块，适配器只产出单个兜底叶节点（覆盖不丢文本，但条款粒度变粗）；`toc` 节点专项排除与跨页表格单元格级证据未实现。

### 4.2 OpenTelemetry spans

- `runtime/observability.py`：`load_observability_config()`（环境变量）→ `start_tracing()` 创建**进程内独立** `TracerProvider` + Pydantic AI `InstrumentationSettings`（不注册全局 provider，避免污染调用方）。
- 接入：`run_agent_review` 打开 `clauselens.review` 根 span（记录 rule_count / exit_code / incomplete / model_requests / tool_successes / tool_attempts / input_tokens / output_tokens）；每条规则打开 `clauselens.rule_review` span（rule.id / category / risk / full_scan / candidate_count / error），并将 `tracing.settings` 设到规则 Agent 的 `agent.instrument`，由 Pydantic AI 原生发出 `invoke_agent clause_rule_*`、`chat <model>`、`execute_tool <name>` 及 harness `guardrail blocked/retried ...` 决策 span；CLI 另记录 `clauselens.parse` 与确定性 `clauselens.review`。
- 导出：
  - 默认 `CLAUSELENS_OTEL_EXPORTER=memory`：CLI 写 `runs/<id>/spans.json`（schemaVersion、spanCount、includeContent、spans[]：traceId/spanId/parentSpanId/name/kind/startTime/endTime/durationMs/status/attributes/events），`run_meta.tracing` 记录 `{enabled, exporter, includeContent, pydanticAiInstrumented, spanCount, spansFile}`；实际模型运行约 108–114 spans（831–843 KB，主要是重复的工具 schema 属性）。
  - `console`：额外打印到 stderr；`otlp`（或设置了 `OTEL_EXPORTER_OTLP_ENDPOINT` / `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`）：按照 OTLP/HTTP 批量转发（endpoint 优先 `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`，其次 `OTEL_EXPORTER_OTLP_ENDPOINT` / `CLAUSELENS_OTEL_ENDPOINT`），同时保留本地 `spans.json`；启动时 `WARNING` 提示可能包含 prompt、工具结果与合同片段。
  - `none`（或 `CLAUSELENS_OTEL_EXPORTER=0/false/off`）：不创建 provider，不写 `spans.json`。
- 隐私：默认 `CLAUSELENS_OTEL_INCLUDE_CONTENT=0`，Pydantic AI 会脱敏 `gen_ai.input.messages` / `output.messages`、工具参数与结果；测试断言 spans 中不含合同原文与 canary。设为 `1` 才记录内容（远程导出前请确认合同授权）。
- 测试：`tests/test_observability.py` 覆盖配置矩阵、禁用 no-op、Agent spans 层级（`clauselens.review → clauselens.rule_review → invoke_agent → chat/execute_tool`）、token/usage 属性、guardrail 决策 span 且无 canary 泄漏、OTLP 隐私警告与 fake exporter 转发、CLI 写/不写 `spans.json` 与 `run_meta.tracing`。
- API：`POST /api/reviews` 的 `mode=agent` 在 `console` / `otlp` 配置下会启动同一 tracing 会话并传入运行时（无本地 run 目录，不写 `spans.json`）；`memory` 默认下 API 不创建 tracing。

## 5. 已知边界（建议审查时重点看）

1. **参数校验类重试的预算计数**：`ModelRetry`（工具内业务校验 + `_reject`）已计入 `retry_rejects_raised` 并在超出 `maxRetryFeedbackTotal` 时触发 `budget_exhausted`；但模型提交的 **JSON 参数 schema 校验失败**发生在进入工具函数之前，这类重试由 Pydantic AI 的每工具 `retries` 限制，最终在消息流中准确计入 `model_retry_feedbacks`，却不经过工具内的 `maxRetryFeedbackTotal` 守卫。极窄边界下可能在触发工具内守卫前先被框架的 `ToolRetriesExceeded` 或 `request_limit` 拦截。
2. **`search_clauses` 暂不支持 clauseTypes 过滤**：当前解析层还没有条款类型批处理结果，工具参数为 `query` / `limit`；检索结果已带 snippet 与偏移并可自动并入候选集。
3. **成本上限**：普通非测试模型且 `maxCostUsdTotal > 0` 时会向 `UsageLimits` 传 `cost_limit`；OpenCode Go 路径因无 `genai-prices` 定价而跳过（否则只会告警不生效），`estimated_cost_usd` 记 0。若改用官方 OpenAI 等已定价模型，建议按 DESIGN §13 做启动期定价校验。
4. **Web 工作台引擎开关**：审查弹窗可选「离线确定性引擎」（默认，零模型调用）或「AI Agent 运行时」（`mode=agent`，真实调用模型）。Agent 模式需服务端配置模型 Key/网关；调用失败（503 模型不可用 / 502 模型请求失败）时不会生成合同或报告，前端展示错误并提供「改用离线引擎重试」。`mode=agent` 通过 API 调用时不会把消息历史落盘到 `runs/`（需要留档请用 CLI `--save-messages`）。Web 首次上传 PDF 且本机有 Docling 时，首次解析需等待模型加载（约 30–60 秒），之后同进程约 2 秒。
5. **Critic 已接入但默认关闭**：`critic_downgraded` / `critic_failed` 与 `OutputGuardrail` 已实现并有测试；真实消融（`docs/ABLATION.md`）显示自动化指标无增益（重跑中 90/90 uphold、0 次干预），默认保持 `critic.enabled=false`，建议移除或仅在人工引文支撑抽检后再评估。
6. **真实模型样本量**：成功记录为 **3 份合成合同 × 1 个模型 × 每份 1 次运行**（8/13/15 个叶子条款），没有 `pass^3`、holdout 或人工 gold；新合成合同上模型与确定性引擎的个别结论可以不同（如采购合同 `ip-ownership`），不能据此宣称泛化或准确率。下一步需要 B0/B2 + holdout 统计 P/R、pass^3 与成本。
7. **Go session 粒度**：当前一次审查运行的 10 个规则 Agent 共享同一个 `OpenAIChatModel` 实例与一个 `x-opencode-session`，Go 正常接受；若未来要求“每个规则会话一个 session”，可在每条规则构建模型/客户端（会增加连接开销）。
8. **`messages.json` 含完整 prompt 与合同摘录**：仅用于本地审计，已被 `runs/` gitignore；`spans.json` 默认脱敏（`includeContent=false`），但开启 `CLAUSELENS_OTEL_INCLUDE_CONTENT=1` 或远程 OTLP 后同样可能含合同摘录，不要提交或外发真实客户合同轨迹。
9. **Docling 边界**：v1 关闭 OCR；扫描件仍拒绝；中文标题依赖正则修正，不识别全部标题风格；`toc` 索引排除、跨页表格单元格级证据、页面截图 bbox 高亮未实现；DOCX 无页码（`page_start=None`），offsetMap 的 bbox 为 `None`。首次调用模型加载耗时见 §4.1；显式 `--parser docling` 不静默回退，缺少依赖/模型时返回明确错误码。
10. **OTel 导出边界**：`spans.json` 是本地可观测性工件，**不是 replay 事实源**（replay 只读 findings/clause_tree/docling/report_context/run_meta/render_manifest）；默认 `pydantic_ai` span 仍包含脱敏后的工具定义 schema，文件约 0.8 MB/次；`include_content=0` 时无法从 spans 看到具体 prompt/工具参数，需要排查时再显式开启本地 `includeContent`。

## 6. 建议的审查顺序

1. `runtime/agent.py`：`RuleDeps`、`record_finding` 的分支处理、`_build_negative_evidence`、`_compute_numeric`、`run_agent_review` / `_run_agent_review` 的异常分级、usage 统计与 tracing span。
2. `runtime/prompts.py` + `runtime/io_guard.py`：可信指令与不可信合同数据的边界。
3. `runtime/budget.py` + `configs/models.yaml`：`RuleBudget` / `GlobalLedger` 与 `UsageLimits` 的对应关系及预算余量（§3.3）。
4. `document/docling_adapter.py` + `document/parser.py`：Docling JSON 映射、标题识别、`offsetMap`、覆盖不变量、引擎选择与回退。
5. `runtime/observability.py` + `cli.py`：OTel 配置、Pydantic AI spans、隐私默认值与 `spans.json` / `run_meta.tracing`。
6. `tests/test_agent_runtime.py`、`tests/test_docling_adapter.py`、`tests/test_observability.py`、`tests/test_cli.py`：按 §2 测试映射逐条核对。
7. 实跑工件：`runs/agent-live-0003`、`0004-vendor`、`0005-saas` 的 `run_meta.json` / `messages.json` / `spans.json`，以及 `runs/parser-pdf-docling-0001/`。
