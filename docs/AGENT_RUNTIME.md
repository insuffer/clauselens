# Agent Runtime 审查说明（P0 补全）

> 对应 DESIGN §5.3 / §5.5 / §5.9 的第一阶段落地：把真实 Pydantic AI Agent 内核接到项目里。
> 代码入口：[`src/clauselens/runtime/agent.py`](../src/clauselens/runtime/agent.py)  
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
| 接入面 | `cli.py` / `api.py` | CLI：`clauselens review ... --mode agent`；API：`POST /api/reviews` 表单 `mode=agent`（Web UI 默认仍走确定性引擎） |
| 配置 | `configs/models.yaml`、`runtime/models.py` | 模型标识、模型参数、预算集中配置；`infer_model` 由 Pydantic AI 解析 provider；`openai` extra 已加入依赖 |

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

已通过 **OpenCode Go** 完成真实模型在线冒烟（`runs/agent-live-0003/`）。

### 3.1 配置

项目根目录 `.env`（已 gitignore）支持：

```text
OPENAI_API_KEY=oc_sk_...                                  # OpenCode Console API key
OPENAI_BASE_URL=https://opencode.ai/inference/go/openai/v1
CLAUSELENS_MODEL=openai-chat:deepseek-v4.1-flash
```

- Go 网关必须带 `x-opencode-session`（缺失会返回 HTTP 400 `MissingSessionID`）。`runtime/models.py` 对 `opencode.ai/inference/...` 的 OpenAI 兼容路径改用 `AsyncOpenAI(default_headers={...})` + `OpenAIProvider(openai_client=...)` + `OpenAIChatModel`，自动补齐 `x-opencode-session: ses_...` 和 `User-Agent: ClauseLens/0.4.1`；Console 给的 `https://opencode.ai/inference/go` 会自动规范化为 `/go/openai/v1`。
- OpenCode TUI 的 `/connect` 凭证保存在 OpenCode 自己的 SQLite 库中，不会自动传入本项目；需要把 Console 的 `oc_sk_...` Key 填进项目 `.env`。

### 3.2 三次实跑记录（含失败复盘）

| 运行 | 结果 | 证据 |
| --- | --- | --- |
| `runs/agent-live-0001` | ❌ 10/10 规则 `ModelTimeoutError` | `.env` 只有 `oc_sk_...` 而没有 `OPENAI_BASE_URL`，项目按默认直连 `api.openai.com`（本机连接超时）。`model_requests=0`、153 秒；旧版 CLI 误报「完成」且退出码 0 → 已修复为 `exitCode=1`、`incomplete=true`、红色失败输出、API 502 |
| `runs/agent-live-0002` | ⚠️ 首次 OpenCode Go：7/10 模型闭合，3 条 Runtime 降级 | ① `no-full-prepayment`：`ToolRetriesExceeded(validation_error)`（`negative.note` 超 300 字 + 长 JSON 截断）；② `unilateral-termination`：`UsageLimitExceeded(tool_calls_limit=10)`；③ `confidentiality-term`：`IncompleteToolCall(max_tokens=1600)`。修复：移除无用的 `negative.note` 字段、Prompt 明确只填 `clause_id`+一句话 reason 并控制工具次数、`max_tokens` 1600→4096、每规则预算调为 8 次请求 / 14 次成功工具调用 / 24 次尝试；`IncompleteToolCall` 归 `verifier_rejected`；Go 跳过不可执行的 `cost_limit` |
| `runs/agent-live-0003` | ✅ **真实模型成功** | `openai-chat:deepseek-v4.1-flash` @ OpenCode Go；10/10 规则由模型写入终态（`createdBy=model`），`needs_human=0`；5 `ok` / 4 `violated` / 1 `missing`；识别 5 项风险（2 高：违约金上限 5%、知识产权；2 中：保密期限缺失、验收标准；1 低：争议解决），评分 88；`model_requests=44`、`tool_successes=54`、`tool_attempts=54`、`model_retry_feedbacks=0`、`provider_retries=0`、`model_error_rules=0`、输入 199,575 tokens / 输出 10,537 tokens、耗时 124.7 秒、`exitCode=0`、`incomplete=false`；`messages.json` 10 条规则共 98 条消息；证据偏移核验 0 失配；`replay` 字节级一致 |

复现命令：

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe -m clauselens review samples\software-development-service.txt --mode agent --out runs\agent-live-0003 --save-messages
```

> Go 订阅内模型不由 `genai-prices` 定价，因此 `estimated_cost_usd=0.0`（真实额度看 OpenCode Console 的 Go usage；本次 44 次请求对应的 allowance 以 Console 为准），`cost_limit` 对 Go 路径不启用，由请求预算与 Go allowance 控制。

## 4. 已知边界（建议审查时重点看）

1. **参数校验类重试的预算计数**：`ModelRetry`（工具内业务校验 + `_reject`）已计入 `retry_rejects_raised` 并在超出 `maxRetryFeedbackTotal` 时触发 `budget_exhausted`；但模型提交的 **JSON 参数 schema 校验失败**发生在进入工具函数之前，这类重试由 Pydantic AI 的每工具 `retries` 限制，最终在消息流中准确计入 `model_retry_feedbacks`，却不经过工具内的 `maxRetryFeedbackTotal` 守卫。极窄边界下可能在触发工具内守卫前先被框架的 `ToolRetriesExceeded` 或 `request_limit` 拦截。
2. **`search_clauses` 暂不支持 clauseTypes 过滤**：当前解析层还没有条款类型批处理结果，工具参数为 `query` / `limit`；检索结果已带 snippet 与偏移并可自动并入候选集。
3. **成本上限**：普通非测试模型且 `maxCostUsdTotal > 0` 时会向 `UsageLimits` 传 `cost_limit`；OpenCode Go 路径因无 `genai-prices` 定价而跳过（否则只会告警不生效），`estimated_cost_usd` 记 0。若改用官方 OpenAI 等已定价模型，建议按 DESIGN §13 做启动期定价校验。
4. **Web 工作台默认仍是确定性引擎**：`/api/reviews` 的 `mode=agent` 已可用（模型失败返回 502），但前端暂未加「Agent 模式」开关；`mode=agent` 通过 API 调用时不会把消息历史落盘到 `runs/`（需要留档请用 CLI `--save-messages`）。
5. **Critic 未接入**：`critic_downgraded` / `critic_failed` 与 `OutputGuardrail` 属于下一步；本次只完成单规则主 Agent。
6. **真实模型样本量**：成功记录只有 **1 份示例合同 × 1 个模型 × 1 次运行**，且预算/Prompt 是针对这次试跑调的；`runs/agent-live-0003` 的 54 次工具调用说明真实模型会探索多个候选，接近 `maxToolCallsPerRule=14` 的单规则峰值 9 次但仍有边界风险。不能据此宣称泛化，下一步需要用 B0/B2 + holdout 统计 P/R、pass^3 与成本。
7. **Go session 粒度**：当前一次审查运行的 10 个规则 Agent 共享同一个 `OpenAIChatModel` 实例与一个 `x-opencode-session`，Go 正常接受；若未来要求“每个规则会话一个 session”，可在每条规则构建模型/客户端（会增加连接开销）。
8. **`messages.json` 含完整 prompt 与合同摘录**：仅用于本地审计，已被 `runs/` gitignore；不要提交或外发真实客户合同的轨迹。

## 5. 建议的审查顺序

1. `runtime/agent.py`：`RuleDeps`、`record_finding` 的分支处理、`_build_negative_evidence`、`_compute_numeric`、`run_agent_review` 的异常分级与 usage 统计。
2. `runtime/prompts.py` + `runtime/io_guard.py`：可信指令与不可信合同数据的边界。
3. `runtime/budget.py`：`RuleBudget` / `GlobalLedger` 与 `UsageLimits` 的对应关系。
4. `tests/test_agent_runtime.py`：按上一节测试映射逐条核对。
5. `run_offline_agent_fixture.py` 生成的 `runs/agent-fixture-0001/messages.json` 与 `run_meta.json`。
