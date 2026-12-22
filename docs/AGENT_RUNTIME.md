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

## 3. 真实模型实跑状态（必须如实说明）

- 代码路径、配置与 provider 初始化已经就绪；`openai` 包安装后 `resolve_agent_model("openai-chat:gpt-4.1-mini")` 解析为 `OpenAIChatModel`。
- 已支持项目根目录 `.env`（`OPENAI_API_KEY` / 可选 `OPENAI_BASE_URL`、`CLAUSELENS_MODEL`；`.env` 已 gitignore，模板 `.env.example`）；不放 Key 时 `.env` 中空值会被忽略。
- **第一次真实模型实跑（`runs/agent-live-0001/`）没有成功**：10/10 条规则均报 `ModelTimeoutError: Request timed out.`，`model_requests=0`、`tool_successes=0`、耗时约 153 秒，全部落为 `needs_human(insufficient_evidence)`。根因是当前机器直连 `api.openai.com` 不可达（`curl` 连接超时），不是 Agent 协议问题。旧版 CLI 把这种全量失败也打印成「Agent 审查完成」并返回退出码 0，是本次修复的缺陷；现已改为：
  - `model_error_rules>0` → `incomplete=true`、`exitCode=1`；
  - CLI 输出红色「Agent 审查失败」+ 首个错误与排查提示，并以退出码 1 结束；
  - API `mode=agent` 在模型请求全失败时返回 HTTP 502，不落库虚假合同。
- 因此目前**仍缺一次成功的真实模型在线冒烟**。要跑通需要可达的模型端点：在 `.env` 配置 `OPENAI_API_KEY` 与 `OPENAI_BASE_URL`（OpenAI 兼容网关/代理），或设置网络代理；并按网关支持调整 `CLAUSELENS_MODEL`。若使用 OpenCode 里连接的 provider，注意 OpenCode V2 的 `/connect` 凭证保存在它自己的 SQLite 库中，不会自动传入本项目，仍需把同一 provider 的 Key/Base URL/模型名填入项目 `.env`（或改用 OpenCode 中自定义 provider 对应的兼容 API Key）。

有可达端点后执行（`--save-messages` 会落盘真实轨迹）：

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe -m clauselens review samples\software-development-service.txt --mode agent --out runs\agent-live-0002 --save-messages
```

## 4. 已知边界（建议审查时重点看）

1. **参数校验类重试的预算计数**：`ModelRetry`（工具内业务校验 + `_reject`）已计入 `retry_rejects_raised` 并在超出 `maxRetryFeedbackTotal` 时触发 `budget_exhausted`；但模型提交的 **JSON 参数 schema 校验失败**发生在进入工具函数之前，这类重试由 Pydantic AI 的每工具 `retries` 限制，最终在消息流中准确计入 `model_retry_feedbacks`，却不经过工具内的 `maxRetryFeedbackTotal` 守卫。极窄边界下可能在触发工具内守卫前先被框架的 `ToolRetriesExceeded` 或 `request_limit` 拦截。
2. **`search_clauses` 暂不支持 clauseTypes 过滤**：当前解析层还没有条款类型批处理结果，工具参数为 `query` / `limit`；检索结果已带 snippet 与偏移并可自动并入候选集。
3. **成本上限**：非测试模型且 `maxCostUsdTotal > 0` 时会向 `UsageLimits` 传 `cost_limit` 并由 `GlobalLedger` 记账；若所选模型没有 `genai-prices` 定价，Pydantic AI 只发出 `CostNotFoundWarning`（不强制拦截）。正式跑真实模型前建议按 DESIGN §13 做启动期定价校验。
4. **Web 工作台默认仍是确定性引擎**：`/api/reviews` 的 `mode=agent` 已可用，但前端暂未加「Agent 模式」开关；`mode=agent` 通过 API 调用时不会把消息历史落盘到 `runs/`（需要留档请用 CLI `--save-messages`）。
5. **Critic 未接入**：`critic_downgraded` / `critic_failed` 与 `OutputGuardrail` 属于下一步；本次只完成单规则主 Agent。
6. **live prompt 可能仍需调优**：离线夹具验证了协议与状态机，真实模型对 `record_finding` 字段的遵循度需用真实 Key 冒烟并通过失败复盘微调 `runtime/prompts.py`。

## 5. 建议的审查顺序

1. `runtime/agent.py`：`RuleDeps`、`record_finding` 的分支处理、`_build_negative_evidence`、`_compute_numeric`、`run_agent_review` 的异常分级与 usage 统计。
2. `runtime/prompts.py` + `runtime/io_guard.py`：可信指令与不可信合同数据的边界。
3. `runtime/budget.py`：`RuleBudget` / `GlobalLedger` 与 `UsageLimits` 的对应关系。
4. `tests/test_agent_runtime.py`：按上一节测试映射逐条核对。
5. `run_offline_agent_fixture.py` 生成的 `runs/agent-fixture-0001/messages.json` 与 `run_meta.json`。
