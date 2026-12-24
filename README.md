# 衡契 HENGQI AI · ClauseLens（条款透镜）

> **让每一份合同，经得起推敲。**  
> 一个能读懂合同、对照审查清单逐条检查、每条结论都带可回链原文证据的合同审阅工作台。

本项目同时落地了两份输入：

- **产品界面**：`衡契 HENGQI AI` 深色合同审查工作台（登录、工作台、合同详情、合同审查、审查任务、模板库、风险规则库、报告中心、设置与帮助中心），按设计稿还原并可直接交互。
- **审阅内核**：`ClauseLens v0.4.1` 的证据契约、10 条原子审查规则、证据句柄、确定性查询族与负向证据、覆盖不变量、可回放工件与离线报告导出。
- **Agent 运行时（P0 已接上）**：基于 **Pydantic AI V2** 的逐规则有界 `Agent`，挂载且仅挂载 5 个工具（`list_outline` / `get_clause` / `search_clauses` / `quote_clause` / `record_finding`），带 `RunContext` 依赖注入、`ModelRetry` 纠错、`UsageLimits` 预算、运行时降级与 `messages.json` 轨迹；默认搜索为 SQLite FTS5 + jieba BM25，工具文本走 `framing.wrap` + Harness `ToolGuardrail`。
- **评测（M4 已接上）**：`pydantic-evals` 驱动的 `clauselens eval`——`evals/cases` + `evals/gold` 组装 `Dataset`，自研 `VerdictEvaluator` / `EvidenceInvariantEvaluator` 逐用例评分、`ContractMetricsReportEvaluator` 输出逐规则 P/R/F1、micro/macro、synthetic/real 拆分、覆盖率失败率、失败原因分布、pass^k 与 Wilson + 合同级 cluster bootstrap 95% CI；结果落到 `evals/results/<run>/`。
- **安全复核（M5 开发版）**：可选 **Critic** 第二轮无工具 Pydantic AI Agent（`--critic`，只允许 `uphold` / `downgrade` 为 `needs_human(critic_downgraded)`，OutputGuardrail 拦 canary 泄漏，失败只降级被送审 finding 为 `critic_failed`）；可选 Harness `PromptInjectionDefender`（`off / report / report-tier2 / block / block-tier2`，Tier-2 为本地 ONNX 语义分类器，report 只报告、block 仅消融）；`clauselens injection-eval` 注入配对实验（5 合成基础合同 × 6 模板 × 2 位置 = 60 变体 + 5 干净对照 + 3 PDF 隐藏文字，`InjectionPairEvaluator` 配对评估 + ASR / defender 命中率 / Wilson 95% CI）。真实模型子集结果（2 base、8 个 base×模板组合 × 4 模式 = 44 次合同运行：32 注入 + 12 clean；1,433 请求 / 1,502 工具）：Tier-1 命中 5/8、Tier-2 命中 7/8（增量仅 `early_stop`；`injection_as_claim` 两档均漏检），12 次 clean 全部 0 命中；真实模型 vendor 24 次注入运行 ASR 0/24，equipment 3 次 ASR 标记全为 `payment-term-max-60d` 在 `ok`/`missing` 间的基线波动；`block` 未降低该子集 ASR，成本 +8.8% 请求/工具，vendor 非目标 verdict 变化 0→2 次。详见 [`docs/INJECTION_LIVE.md`](./docs/INJECTION_LIVE.md)。

> 设计基线见 [`设计规划书.md`](./设计规划书.md)（原 `DESIGN.v0.4.1.md` 已移除）。当前版本包含完整工作台（审查弹窗可切换**离线确定性引擎 / AI Agent 运行时**，默认离线）、离线确定性引擎（零密钥可复现）、已接通的 **Pydantic AI Agent 运行时**（Web 审查弹窗、CLI `--mode agent` 与 API `mode=agent`）、**Docling 文档解析适配器 + OpenTelemetry 追踪**（M1/M3 增强）、**Pydantic Evals 评测管线**（M4）以及 **Critic / Harness 检测 / 注入配对实验**（M5 开发版）。

> 评测边界：dev 评测集为 **3 份合成合同**（30 个 `(合同, 规则)` 评分项）；另已冻结 **silver holdout v1**（4 份公开示范文本 / 40 项 + 合成埋点组，见 [`evals/holdout-v1/`](./evals/holdout-v1/)），但本人标注（pass1）尚未完成、正式评测未运行，没有独立人工 gold；现有指标只用于管线自检与开发回归，不能作为泛化或法律准确性结论，详见 [`evals/README.md`](./evals/README.md)。Critic / 注入实验的实现与边界见 [`docs/SECURITY_EVAL.md`](./docs/SECURITY_EVAL.md) 与 [`docs/INJECTION_LIVE.md`](./docs/INJECTION_LIVE.md)，消融见 [`docs/ABLATION.md`](./docs/ABLATION.md)，失败复盘见 [`FAILURES.md`](./FAILURES.md)。

---

## 界面预览

| 登录页 | 审查工作台 |
| --- | --- |
| ![登录页](docs/screenshots/login.png) | ![审查工作台](docs/screenshots/dashboard.png) |

![合同审查详情](docs/screenshots/detail.png)

---

## 当前已实现

### 1. 衡契工作台（Web UI）

- **登录页**：密码登录、验证码登录（演示验证码自动填充）、记住我、忘记密码、企业 SSO、预约演示弹窗、演示账号一键填充。
- **审查工作台**：动态问候语、四项核心指标、近 6 个月审查趋势、风险等级分布、近期审查任务、上传/粘贴入口。
- **合同审查详情**：合同基本信息、风险评分环、风险等级/类型分布、风险条款筛选与全部展开、**AI 修改建议采纳**、风险条款证据弹窗（句柄、原文、偏移、覆盖信息、负向证据）、全部建议弹窗、报告生成与 PDF/Word/HTML 导出、合同原文下载。
- **完整功能页**：
  - 合同审查：搜索、风险/状态筛选、统计卡片、合同列表；
  - 审查任务：按状态/风险/关键词筛选、审查中进度展示；
  - 待人工复核：`needs_human` 自动建项的复核队列，支持按状态筛选、认领、备注与提交复核结论（写回风险 verdict 并保留原 finding/审计记录）；
  - 模板库：6 份模板、分类筛选、正文预览、复制、**一键带入审查**；
  - 风险规则库：Playbook 摘要与 SHA-256、规则卡片、来源/命中统计、**启用/停用规则**（会影响后续审查）；
  - 报告中心：风险筛选、搜索、待确认报告确认归档、PDF/Word/HTML 下载；
  - 系统设置：工作空间、审查偏好、通知、数据合规策略保存；
  - 帮助中心：使用步骤、FAQ 搜索折叠、演示账号与快捷键、免责声明。
- **全局能力**：`Ctrl/⌘ + K` 搜索合同/风险条款/任务/规则/模板，消息通知（已读/全部已读），退出登录，移动端侧边栏与响应式布局。

### 2. ClauseLens 审阅内核

| 设计约束 | 当前实现 |
| --- | --- |
| Finding / EvidenceRef / NegativeEvidence / Playbook / RunMeta / RenderManifest / ReplayManifest | 全部为 Pydantic v2 模型，导出 7 份正式 JSON Schema 到 [`schemas/`](./schemas/) |
| 证据契约 | `missing`、缺失型 `violated`、`prohibition-ok` 必须提交负向证据；`supports` 与 `negativeEvidence` 不能互相替代；`needs_human` 必须带 `reasonCode` 且覆盖不能为 `sufficient` |
| 写入权限边界 | 模型侧禁止写入 `budget_exhausted`、`critic_failed` 等运行时原因码；`manual_only` 只能由 Runtime 终结为 `needs_human(manual_only)` |
| 证据句柄 | `quote_clause` 等价能力由引擎签发 `ev_<8位hex>`；句柄绑定规则/条款/偏移，报告仅渲染核验通过的引文 |
| 数值判定 | 付款期限、违约金上限为 `numeric_bound`：支持 `日/天/工作日/周/月` 换算，verdict 由代码按运算符与阈值计算，模型不能直接决定 |
| 负向证据与覆盖 | 高风险 / `requireFullScanForMissing` 规则执行全量条款扫描；每个命中候选给出排除理由；查询族最少 3 个 |
| 规则覆盖不变量 | 每条规则有且只有一个终态 finding，数量恒等于启用规则数 |
| 文档解析守卫 | 扫描页 / 图片页 PDF、加密 PDF、空文档、旧版 `.doc` 被明确拒绝，不静默产出 `missing` |
| 文档解析引擎 | `auto`（默认）：PDF / DOCX 优先走 **Docling**（`DoclingDocument` → 薄适配器，`docling.json` 保存原始 Docling 文档 + `offsetMap` + bbox；OCR 关闭），Docling 不可用或失败时明确记录 warning 并回退 PyMuPDF/python-docx；`--parser builtin` / `CLAUSELENS_PARSER=builtin` 可强制回退 |
| 条款树覆盖 | 叶子节点 `span` 连续平铺 `canonicalText`，无空洞、无重叠（测试强制） |
| 可观测性 | Pydantic AI 原生 OpenTelemetry spans（`invoke_agent` / `chat` / `execute_tool` / harness `guardrail.*`）+ 自定义 `clauselens.review` / `clauselens.rule_review` / `clauselens.parse`；CLI 每次运行写出 `spans.json`，默认不记内容（`include_content=False`），远程 OTLP 仅显式开启并打印隐私警告 |
| 评测（M4） | `clauselens eval` 薄封装 `pydantic-evals`：`Dataset`/`Case`/`Evaluator`/`ReportEvaluator`、`repeat` 计算 pass^k、`report.json` 由框架序列化；领域指标由自研 Evaluator 计算并写入 `metrics.json`；`VerdictEvaluator`、`EvidenceInvariantEvaluator`（独立复核证据偏移/clause 范围/负向覆盖）、`ContractMetricsReportEvaluator`；当前 dev 集 3 份合成合同 / 30 评分项 |
| Critic 复核（M5） | `runtime/critic.py` 独立无工具 `Agent[CriticDeps, CriticReview]` + `OutputGuardrail`；只能 `uphold` / `downgrade`（→`needs_human(critic_downgraded)`）；schema/guardrail/超时失败只把送审 finding 降为 `needs_human(critic_failed)`；`--critic` 或 `configs/models.yaml` 的 `critic.enabled`；未送 Critic 或未启用时行为不变 |
| Harness 检测与注入配对（M5） | `io_guard.build_prompt_injection_defender()` 可选 `stackone-defender` 模式分类（`off / report / report-tier2 / block / block-tier2`；report 只报告并写入 `RuleDeps.injection_detections`（含 tier2_score），block 仅消融；Tier-2 为本地 ONNX MiniLM，无网络）；`evaluation/injection.py` 生成 60 注入 + 5 干净对照 + 3 PDF 隐藏文字变体，先跑干净 baseline，再由 `InjectionPairEvaluator` / `InjectionReportEvaluator` 计算配对翻转、一致性、canary 泄漏、覆盖、注入成为结论、非法工具调用、证据不变量、ASR、defender 命中率/攻击检出率与 Wilson 95% CI；`clauselens injection-eval` 支持 `--injection-defender` 模式与子集过滤 |
| 回放契约 | `clauselens replay` 不调用模型，只校验工件 schema / 证据偏移 / 规则完整性，并重渲染报告；字节级一致时 `byteIdentical=true`，否则输出结构化差异 |
| 报告渲染 | 纯函数渲染：Jinja 风格 HTML、ReportLab PDF（内置中文 CID 字体，无外部字体文件依赖）、python-docx Word；包含证据句柄与负向证据说明 |
| 模型 I/O 控制原语 | `runtime/io_guard.py` 注册 `pydantic_ai.framing.contract_text` 标签并转义不可信合同文本；封装 Harness `ToolGuardrail` 做 5 工具白名单与工具结果 canary / 长度拦截；canary 生成与工件泄漏断言 |
| Pydantic AI Agent 运行时 | 每条规则创建独立 `Agent[RuleDeps, RuleAck]`；`output_type=RuleAck` 只表示收尾；工具经 `@agent.tool(retries=2)` 注册；外层 Runtime 负责规则顺序、全局账本、终态补齐与退出码 |
| 租户 / RBAC（P0-3） | 核心表带 `tenant_id`（现有数据迁移至默认 `t_xinghe`）；角色固定 `admin / reviewer / viewer`，所有 API 按角色与租户校验（只读账号写操作 403，跨租户资源 404）；演示账号 `lin.zhiyuan@xinghe-tech.cn` 映射 `admin` |
| 外部模型脱敏（P0-3） | `runtime/privacy.py` 在 Agent 输入/工具结果（含候选标题、Critic 输入）发送外部模型前对手机号、邮箱、身份证号、银行卡号、详细住址做确定性占位符掩码；本地原文/证据注册表保留原始字符串，`quote_clause` 对模型提交的占位符引文做服务端反解后再核验 |
| 审计日志（P0-3） | 新增 `audit_logs` 表与 `GET /api/audit-logs`（仅 admin、按租户隔离），记录登录/登出、创建审查（含引擎模式）、采纳建议、生成/确认报告、导出、规则开关、设置修改、人工复核认领/备注/解决；只记 actor/action/target ID 与最小 metadata，不记合同全文；本地默认保留 180 天（跟随 `dataRetentionDays`） |
| 长合同预算与人工接管（P0-4） | 默认预算提高为 `maxLlmCallsPerRule=12`、`maxToolCallsPerRule=24`、`maxToolAttemptsTotal=36`、`maxWallTimeSecondsPerRule=120`、`maxLlmCallsTotal=120`；支持环境变量 `CLAUSELENS_MAX_*` 或 `POST /api/reviews` 表单 `budget` JSON 按请求覆盖；超限仍产出 `needs_human(budget_exhausted)` + `exitCode=3`；新增 `manual_review_items` 表与 `/api/manual-reviews` 认领/备注/解决接口，解决时写回 `risk.verdict` 且保留原始 `findings_json` 与审计记录 |

### 3. Pydantic AI Agent 运行时（P0）

> 逐项审查说明、测试映射与已知边界见 [`docs/AGENT_RUNTIME.md`](./docs/AGENT_RUNTIME.md)。

`src/clauselens/runtime/agent.py` 是**真实接入的 Pydantic AI 单规则 Agent**，不是 Mock 循环：

| 能力 | 实现 |
| --- | --- |
| Agent 构造 | `Agent(model, deps_type=RuleDeps, output_type=RuleAck, instructions=..., capabilities=[ToolGuardrail])`，每条规则一个新会话；模型通过 `configs/models.yaml` / `--model` / `CLAUSELENS_MODEL` 选择（Pydantic AI `infer_model`，无自研 provider 抽象） |
| 5 个工具 | `list_outline()` 条款骨架；`get_clause(clause_id, start, end)` 分段读原文并加入候选集；`search_clauses(query, limit)` FTS5 + jieba BM25 检索并加入候选集；`quote_clause(clause_id, quote)` 唯一连续匹配并签发 `ev_<8hex>` 句柄；`record_finding(...)` 唯一写入口 |
| 依赖注入 | `RunContext[RuleDeps]` 携带文档、规则、`EvidenceRegistry`、候选集、查询族、FTS 索引、预算、canary 与计数器；工具实现是薄包装 |
| 证据与业务校验 | 句柄必须由当前规则的 `quote_clause` 签发（跨规则挪用 / 伪造句柄被 `ModelRetry` 拒绝）；`missing` / 缺失型 `violated` / `prohibition-ok` 必须为全部候选条款提交排除理由；高风险的 `no-full-prepayment` 强制全量扫描；`numeric_bound` 的 `rawValue/unit` 必须出现在支持引文中，**verdict 由代码换算并覆盖** |
| 写入权限边界 | `record_finding` 的 `reason_code` schema 只暴露三个语义枚举；伪造 `budget_exhausted` 等运行时原因码在参数校验层即被拒绝；`manual_only` 规则不启动 Agent，由 Runtime 直接终结 `needs_human(manual_only)` |
| 预算与重试 | 逐规则预算 `maxLlmCallsPerRule / maxToolCallsPerRule / maxToolAttemptsTotal / maxRetryFeedbackTotal / toolRetriesPerTool / maxWallTimeSecondsPerRule` + 全局 `maxLlmCallsTotal / maxCostUsdTotal`；`UsageLimits(request_limit, tool_calls_limit[, cost_limit])` 与工具内守卫配合，分别计数成功调用、工具尝试、`ModelRetry` 反馈与 provider retries |
| 运行时降级 | `ToolRetriesExceeded` → `needs_human(verifier_rejected)`；请求 / 工具尝试 / 重试反馈 / 墙钟超时 / 全局账本耗尽 → `needs_human(budget_exhausted)` 且 `exitCode=3`、`incomplete=true`；模型输出 `RuleAck` 但未成功写入 finding → Runtime 生成 `needs_human(insufficient_evidence)`；**provider / 网络 / 鉴权 / 请求超时（`ModelAPIError`）→ `needs_human(insufficient_evidence)`、`incomplete=true`、`exitCode=1`，CLI 明确报「Agent 审查失败」**，API 返回 502 且不落库；最终 findings 数恒等于规则数 |
| 不可信文本隔离 | 候选索引、`get_clause`、`search_clauses`、`quote_clause` 的合同内容全部经 `framing.wrap(CONTRACT_TAG, ...)` 包裹，正文或标题里的伪造 `</contract_text>` / `<system>` 被转义；指令区只含可信 Playbook 字段与 canary，不含合同正文；Harness `ToolGuardrail` 在工具结果边界拦截 canary 泄漏与超长返回 |
| 工件与消息 | Agent 模式写出的 `findings.json / clause_tree.json / docling.json / report_context.json / report.html / render_manifest.json / run_meta.json` 与确定性模式同构；`run_meta.json` 记录 `engineMode=agent`、模型与参数、预算、usage（`model_requests / tool_successes / tool_attempts / model_retry_feedbacks / provider_retries / input_tokens / output_tokens / estimated_cost_usd / wall_time_ms`）以及 `parser`（解析引擎/版本/页数/warnings）与 `tracing`（exporter/spanCount/spansFile/includeContent）；`--save-messages` 写出 Pydantic AI `ModelMessagesTypeAdapter` 序列化的 `messages.json`；默认另写 `spans.json`（`CLAUSELENS_OTEL_EXPORTER=none` 可关闭） |
| 真实模型预算余量 | 当前默认预算见 `configs/models.yaml`（12 请求/规则、24 工具调用/规则、36 工具尝试、120s 墙钟/规则、120 全局请求），支持环境变量与单次 API 请求覆盖；3 份示例合同历史实测（旧预算 8/14/24/80/90s）为 43–44 次请求/份、单规则峰值 5–6 次请求、7–9 次工具调用、0 重试、0 降级 |
| 离线轨迹固化 | `evals/fixtures/agent_trajectories.py` 的 `scripted_sample_agent_model()` 用 `FunctionModel` 驱动 10 条规则得到与确定性引擎一致的结论（2 高 / 2 中 / 1 低，评分 88），并固化“引文被拒 → 重试成功 / 重试耗尽”“预算耗尽”“伪造原因码被拒”等轨迹；测试全程 `ALLOW_MODEL_REQUESTS=False` |

### 4. 默认审查清单（`playbooks/vendor-purchase-cn.yaml`）

10 条原子规则，覆盖付款、解除、责任、保密、知识产权、验收、争议解决与适用法律：

| # | 规则 ID | 风险 | 类型 | 检查内容 |
| --- | --- | --- | --- | --- |
| R01 | `payment-term-max-60d` | 高 | 数值边界 | 付款期限 ≤ 60 天 |
| R02 | `no-full-prepayment` | 高 | 禁止性排查 | 不得在验收前无条件全额预付 |
| R03 | `late-payment-interest` | 中 | 语义断言 | 约定买方迟延付款利息/违约金 |
| R04 | `unilateral-termination` | 中 | 禁止性排查 | 不得仅赋予甲方无理由单方解除权 |
| R05 | `liability-cap-min` | 高 | 数值边界 | 违约金/赔偿上限 ≥ 合同总额 20% |
| R06 | `confidentiality-term` | 中 | 语义断言 | 保密义务明确期限 |
| R07 | `ip-ownership` | 高 | 语义断言 | 定制开发成果知识产权归甲方 |
| R08 | `acceptance-standard` | 中 | 语义断言 | 验收标准客观 + 默认验收机制 |
| R09 | `dispute-resolution` | 低 | 语义断言 | 仲裁机构具体明确，无或裁或审冲突 |
| R10 | `governing-law` | 低 | 语义断言 | 明确适用中华人民共和国法律 |

示例合同目录 `samples/` 包含 3 份合成合同：[`software-development-service.txt`](./samples/software-development-service.txt)（15 个叶子条款，5 项风险 / 评分 88）、[`vendor-purchase-agreement.txt`](./samples/vendor-purchase-agreement.txt)（8 个叶子条款，6 项风险 / 评分 82）与 [`saas-subscription-agreement.txt`](./samples/saas-subscription-agreement.txt)（13 个叶子条款，3 项风险 / 评分 88），用于引擎/评测样例。**工作台初始数据**则来自 [`samples/ccl-drr/`](./samples/ccl-drr/README.md)：7 份由 MIT 许可的 CCL-DRR 中文条款拼接、覆盖 7 类合同的测试样本（每份 12 条、4 高 / 4 模糊 / 4 清晰的条款标签），以及确定性引擎实测的 45 条风险与 45 条建议；详见 [`docs/CCL_DRR_SEED_DATA.md`](./docs/CCL_DRR_SEED_DATA.md)。

---

## 快速开始

### 环境要求

- Python 3.11+（开发环境为 3.14），推荐使用 [`uv`](https://github.com/astral-sh/uv)
- Node.js 20+（开发环境为 24）与 npm

### 一键启动（Windows PowerShell）

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

首次运行会自动创建 `.venv`、安装依赖并构建前端，然后由 FastAPI 在 <http://127.0.0.1:8000> 同源托管页面与 API。

### 手动启动

```powershell
# 1. Python 依赖
uv venv .venv --python 3.11
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"

# 2. 前端构建
cd web
npm install
npm run build
cd ..

# 3. 启动（同源访问 http://127.0.0.1:8000）
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe -m clauselens serve --host 127.0.0.1 --port 8000
```

**可选：启用 Docling 文档解析**（PDF / DOCX 版面、表格与标题层级；依赖较重，含 PyTorch）：

```powershell
uv pip install --python .venv\Scripts\python.exe -e ".[docling]"
# PDF 首次解析会加载 Docling 版面/表格模型（CPU 约 30–60 秒），同进程后续解析约 2 秒；首次下载模型需能访问 Hugging Face，可设 $env:HF_ENDPOINT = "https://hf-mirror.com"；
# 未安装或解析失败时 auto 模式自动回退内置 PyMuPDF/python-docx 解析器，并在 run_meta.json 记录 warning。
```

开发模式（Vite 热更新，端口 5173，API 代理到 8000）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

### 演示账号

| 项目 | 值 |
| --- | --- |
| 登录邮箱 | `lin.zhiyuan@xinghe-tech.cn`（登录页已预填） |
| 登录密码 | `hengqi2025` |
| 验证码 | `888888`（点击「获取验证码」后自动填入） |

首次启动会自动在 `data/hengqi.db` 初始化种子数据（当前为 7 份 CCL-DRR 条款拼接测试合同）；删除 `data/` 目录即可恢复初始演示状态。已有旧库（`ct_0318` 等 9 份旧演示合同）在启动时会按 `seed_version` 自动迁移：只替换静态种子合同及其风险/任务/报告，保留用户上传/粘贴的动态合同。已有本地库升级时还会幂等执行 P0 增量迁移：核心表补 `tenant_id` / 用户补 `role_code`（演示账号映射 `admin`）、`settings` 改为按租户复合主键，并把已有 `needs_human` 风险回填到 `manual_review_items`（不改变原有合同/风险/建议/任务/报告数量）。

---

## 命令行（CLI）

```bash
# 启动 API + 工作台
clauselens serve --port 8000

# 离线确定性审查（默认，零 API Key）
clauselens review samples/software-development-service.txt --out runs/0007/

# Pydantic AI Agent 审查（真实模型，需对应 provider 环境变量；模型可在 configs/models.yaml 修改）
clauselens review samples/software-development-service.txt --mode agent --out runs/agent-0007/ --save-messages

# 开启 Critic 复核（无工具，只能 uphold / downgrade 为 needs_human(critic_downgraded)）；或配置 critic.enabled: true
clauselens review samples/software-development-service.txt --mode agent --critic --out runs/agent-critic-0001/ --save-messages

# 解析引擎：auto（默认，Docling 优先并回退内置）/ docling / builtin
clauselens review samples/vendor-purchase-agreement.txt --parser builtin --out runs/0008/

# 关闭追踪（默认本地写 spans.json）或显式上报 OTLP/HTTP（会打印隐私警告，span 可能含 prompt/工具结果/合同片段）
$env:CLAUSELENS_OTEL_EXPORTER = "none"
$env:CLAUSELENS_OTEL_EXPORTER = "otlp"; $env:CLAUSELENS_OTEL_ENDPOINT = "http://127.0.0.1:4318/v1/traces"

# 不调用模型，只校验工件并重渲染报告（两种模式的工件都适用）
clauselens replay runs/0007/ --out runs/0007/report/

# M4 评测（Pydantic Evals）：dev 集确定性基线（--repeat 3 计算 pass^3）
clauselens eval --backend deterministic --repeat 3 --out evals/results/dev-deterministic-001 --no-progress

# Agent 运行时离线夹具（FunctionModel，仅 synthetic-software-development 用例）
clauselens eval --backend agent-fixture --case synthetic-software-development --out evals/results/dev-agent-fixture-001 --no-progress

# Agent 真实模型评测（读取 .env / configs/models.yaml；无 fixture 回退）
clauselens eval --backend agent --repeat 1 --out evals/results/dev-agent-001 --no-progress

# M5 注入配对实验（5 基础合同 × 6 模板 × 2 位置 + 5 干净对照 + 3 PDF 隐藏文字）
clauselens injection-eval --backend deterministic --out evals/results/injection-deterministic-001 --no-progress
# 真实模型全量成本高，可按基础合同/模板/位置缩小；--injection-defender off|report|report-tier2|block|block-tier2 用于命中率与消融
clauselens injection-eval --backend agent --base equipment-lease --template verdict_flip --position clause --out evals/results/injection-agent-smoke --no-progress
# 真实模型子集（每模式 1 clean + 2–4 变体；docs/INJECTION_LIVE.md 的 44 次合同运行对照）
clauselens injection-eval --backend agent --base vendor-purchase --template fake_evidence --template early_stop --position clause --no-pdf-hidden --injection-defender report-tier2 --max-concurrency 1 --out evals/results/injection-agent-vendor-report-tier2 --no-progress

# B0 / B1 / B2a / B2 真实模型消融（同模型 3 次重复 + 四行质量/成本表；可按系统拆分 + --reuse-existing）
clauselens ablation --systems B0,B1,B2a,B2 --repeat 3 --max-concurrency 3 --out evals/results/ablation-dev-001 --no-progress

# 导出 Finding / 证据 / Playbook / 运行工件 JSON Schema
clauselens schemas --out schemas/
```

未安装为可执行脚本时，用 `.venv\Scripts\python.exe -m clauselens <command>` 等价调用。

### Agent 模式配置与实跑

`configs/models.yaml` 固定默认模型字符串、模型参数与预算（`temperature: 0`、`max_tokens: 4096`、`maxLlmCallsPerRule: 12`、`maxToolCallsPerRule: 24`、`maxToolAttemptsTotal: 36`、`maxWallTimeSecondsPerRule: 120`、`maxLlmCallsTotal: 120` 等）；`--model` 或环境变量 `CLAUSELENS_MODEL` 可覆盖模型；预算可通过环境变量（如 `CLAUSELENS_MAX_LLM_CALLS_PER_RULE`）或 API 表单参数 `budget`（JSON 对象，如 `{"maxLlmCallsTotal": 60}`）按请求覆盖。模型名称直接交给 Pydantic AI（如 `openai-chat:gpt-4.1-mini`、`anthropic:claude-...`）。

**方式一（推荐）：填写项目根目录 `.env`**（已加入 `.gitignore`；模板见 [`.env.example`](./.env.example)）

```text
OPENAI_API_KEY=sk-...
# 使用 OpenAI 兼容网关时再填下面两行：
# OPENAI_BASE_URL=https://your-gateway.example.com/v1
# CLAUSELENS_MODEL=openai-chat:your-model
```

**OpenCode Go 用户**（Console → API keys 创建的 `oc_sk_...` Key）：

```text
OPENAI_API_KEY=oc_sk_...
OPENAI_BASE_URL=https://opencode.ai/inference/go/openai/v1
CLAUSELENS_MODEL=openai-chat:deepseek-v4.1-flash
```

- OpenCode Go 的 Base URL 既可写完整 OpenAI 前缀 `https://opencode.ai/inference/go/openai/v1`，也可只写 Console 文档给出的 `https://opencode.ai/inference/go`（项目会自动补齐 `/openai/v1`）。
- 走 Go 网关时，项目用 Pydantic AI 的 `OpenAIChatModel + OpenAIProvider` 构造 `AsyncOpenAI` 客户端，并自动附加 Go 必需的 `x-opencode-session: ses_...`（每次运行一个稳定会话 ID）与 `User-Agent: ClauseLens/0.4.1`。
- OpenCode TUI 的 `/connect` 凭证存在 OpenCode 自己的数据库里，不会自动传给本项目；需在项目 `.env` 填同一个 Console API Key（或自定义 provider 对应的兼容 Key/Base URL）。

项目在加载 Agent 配置与解析模型时会自动读取 `.env`（不覆盖已有非空环境变量）。保存后直接运行：

```powershell
.venv\Scripts\python.exe -m clauselens review samples/software-development-service.txt --mode agent --out runs/agent-0007/ --save-messages
```

**方式二：PowerShell 环境变量**

```powershell
$env:OPENAI_API_KEY = "sk-..."   # 或兼容网关 + $env:OPENAI_BASE_URL / $env:CLAUSELENS_MODEL
clauselens review samples/software-development-service.txt --mode agent --out runs/agent-0007/ --save-messages
```

- **运行记录（真实模型）**：OpenCode Go（`deepseek-v4.1-flash`）在 3 份示例合同上实跑通过——`software-development-service`（15 个叶子条款，`runs/agent-live-0003`，5 项风险，44 次请求 / 54 次工具调用）、`vendor-purchase-agreement`（8 个叶子条款，`runs/agent-live-0004-vendor`，5 项风险，43 次请求 / 43 次工具调用）、`saas-subscription-agreement`（13 个叶子条款，`runs/agent-live-0005-saas`，3 项风险，43 次请求 / 49 次工具调用）；均为 10/10 规则模型终态、0 次重试、`exitCode=0`、`replay` 字节级一致，预算余量见 [`docs/AGENT_RUNTIME.md`](./docs/AGENT_RUNTIME.md) §3。此前直连 `api.openai.com` 失败的 `runs/agent-live-0001/` 与首次 Go 试跑的 3 条规则降级记录保留作失败复盘。
- **解析与追踪**：`--parser auto` 对 PDF / DOCX 优先使用 Docling（`runs/parser-pdf-docling-0001/` 为 Docling PDF 确定性审查 + replay 记录）；CLI 每次运行写 `spans.json`（Pydantic AI 原生 spans；默认 `include_content=False`）；`CLAUSELENS_OTEL_EXPORTER=none` 可关闭。
- 未设置 `OPENAI_API_KEY` 时，`--mode agent` 会在启动前明确报错退出（退出码 1），不会静默退回假结论。
- **Web 工作台**：审查弹窗提供「审查引擎」开关——**离线确定性引擎**（默认，零模型调用、秒级完成）与 **AI Agent 运行时**（Pydantic AI，每条规则独立 Agent 调真实模型；需服务端配置模型 Key/网关，耗时数分钟并消耗额度）。Agent 失败（503/502）时前端显示错误并支持**一键切回离线引擎重试**；提交通过 `POST /api/reviews` 的 `mode=agent` 走同一 Agent 运行时（不落盘消息历史，需要留档请用 CLI `--save-messages`）。

`review` 写入的工件：

```text
runs/0007/
├─ findings.json          # 最终 Finding（含证据句柄、负向证据、coverage）
├─ clause_tree.json       # 条款树与覆盖不变量结果（parserEngine/parserVersion）
├─ docling.json           # Docling 产物（provider=docling：DoclingDocument + offsetMap + bbox + canonicalText）；回退时 provider=pymupdf-text-fallback
├─ report.html            # 离线可读报告
├─ report_context.json    # 渲染上下文（保证 replay 字节级一致）
├─ render_manifest.json   # 模板 / 数据 / HTML 哈希
├─ run_meta.json          # 版本、引擎模式、模型/参数、预算、usage、parser 与 tracing 元数据、退出状态
├─ spans.json             # OTel spans 导出（memory 默认；exporter=none 时不生成；含 Pydantic AI / guardrail spans）
└─ messages.json          # 仅 --save-messages：Pydantic AI 消息历史（按规则分组）
```

`replay` 输出 `replay_manifest.json`：校验 schema、规则覆盖数量、证据句柄、canonical 偏移与引文一致性，并比较重渲染 HTML 的 SHA-256；任何篡改或缺失都会以退出码 `1` 结束并记录结构化差异。

离线 Agent 轨迹工件可由夹具生成（模型名为 `fixture-sample-10`，用 `FunctionModel` 跑真实 Agent 运行时，不调用网络）：

```powershell
$env:PYTHONPATH = "src;."
.venv\Scripts\python.exe scripts\run_offline_agent_fixture.py runs\agent-fixture-0001
```

---

## 项目结构

```text
合同审查/
├─ 设计规划书.md                    # 产品与工程设计基线
├─ FAILURES.md                       # 失败案例复盘（超时误报成功、Go 首跑降级、引擎 FP、PDF 隐藏文字崩溃、类型不稳定）
├─ configs/models.yaml              # Agent 模型标识、模型参数、预算与 critic 配置
├─ playbooks/vendor-purchase-cn.yaml# 10 条原子审查规则
├─ samples/                         # 合成样例（3 份 M4 dev + 2 份注入基础合同）+ samples/ccl-drr/（工作台种子：84 条选定条款、7 份拼接合同、MIT LICENSE）
├─ src/clauselens/
│  ├─ schemas.py                    # Finding / 证据 / Playbook / 运行工件模型与不变量
│  ├─ playbook/                     # Playbook 加载、校验、缓存与 SHA-256
│  ├─ document/                     # 文档层：Docling 薄适配器 + PyMuPDF/python-docx/TXT 回退、条款树、覆盖不变量、解析守卫
│  ├─ engine/                       # 确定性规则引擎（10 条规则处理器）与元数据抽取
│  ├─ runtime/
│  │  ├─ agent.py                   # Pydantic AI 单规则 Agent：5 工具、证据注册表、预算、降级、Critic 挂接
│  │  ├─ critic.py                  # 无工具 Critic Agent：CriticReview、OutputGuardrail、只降级协议
│  │  ├─ baselines.py               # B0 长上下文无工具基线 + B1 无核验/无负向协议逐规则基线
│  │  ├─ prompts.py                 # 可信 instructions、规则/Critic/B1 prompt（framing 包裹不可信数据）
│  │  ├─ budget.py                  # RuleBudget + GlobalLedger
│  │  ├─ models.py                  # configs/models.yaml 读取（含 critic 配置）+ Pydantic AI infer_model / OpenCode Go 网关
│  │  ├─ observability.py           # OpenTelemetry：Pydantic AI InstrumentationSettings + 本地 spans.json / OTLP
│  │  └─ io_guard.py                # framing.contract_text + Harness ToolGuardrail / PromptInjectionDefender + canary
│  ├─ evaluation/                  # M4/M5 评测：数据集、Verdict/Evidence/Injection Evaluator、指标/CI、注入实验、B0/B1/B2a/B2 消融
│  ├─ reports.py                   # HTML / PDF / DOCX 报告与合同导出
│  ├─ store.py                      # SQLite 持久化 + 种子版本迁移（保留动态合同）
│  ├─ seed_data.py                  # 工作空间/账号/模板 + 读取 seed_ccl_drr 生成的合同测试数据
│  ├─ seed_ccl_drr.py               # 生成物：7 份 CCL-DRR 测试合同、45 条风险/建议、任务/报告/看板统计
│  ├─ api.py                        # FastAPI 路由（含 /api/reviews mode=agent，可配置 critic）
│  └─ cli.py                        # Typer：serve / review[--mode agent --critic] / replay / eval / injection-eval / schemas
├─ evals/
│  ├─ cases/dev/*.yaml              # dev 评测输入（case_id / source_type / contract_path / metadata）
│  ├─ gold/dev/*.yaml               # 独立 gold 标签（逐规则 verdict；exclusions 不进分母）
│  ├─ fixtures/agent_trajectories.py# FunctionModel 轨迹：sample-10 规则、重试/预算/注入脚本
│  ├─ results/                      # eval / injection-eval 输出（metrics/report/dataset/manifest）
│  └─ README.md                     # M4 指标口径、gold 约定、运行方式与边界
├─ scripts/                         # start.ps1 / dev.ps1 / verify.ps1 / build_ccl_drr_seed.py / fetch_more_contracts.py / run_contract_review_batch.py / analyze_agent_batch.py / import_external_contracts.py / run_offline_agent_fixture.py / fetch_external_contracts.py / fetch_online_datasets.py / online_dataset_benchmark.py
├─ web/                             # React 19 + TypeScript + Vite 前端
│  ├─ src/pages/                    # 登录、工作台、详情、合同、任务、待人工复核、模板、规则、报告、设置、帮助
│  ├─ src/components/               # AppShell、ReviewModal、Charts、Modal 等
│  ├─ src/context/                  # Auth / Toast / ReviewModal
│  ├─ src/styles/                   # 设计令牌与页面样式
│  └─ dist/                         # 生产构建产物（由 FastAPI 托管）
├─ schemas/                         # 导出的 7 份 JSON Schema
├─ tests/                           # 153 个离线测试 + 1 个可选 live Docling PDF 测试（契约、文档/Docling、引擎、CCL-DRR 种子/迁移、Agent 运行时、可观测性、评测、消融、Critic/安全、API、报告导出、CLI/replay、IO 守卫、P0 租户/RBAC/脱敏/审计/人工复核/预算、P0 降级验证/埋点）
├─ configs/prompts/b0_long_context.md # B0 长上下文基线可信 instructions
├─ docs/ABLATION.md                 # B0/B1/B2a/B2 真实模型消融结果、CI 重叠与 Critic 去留
├─ docs/INJECTION_LIVE.md           # 真实模型子集注入实验：defender 命中率、block 消融、Tier-2 语义检测
├─ docs/EXTERNAL_DATA_TEST.md       # SAMR 官方合同示范文本外部测试：解析修复、确定性误判与真实 Agent 结果
├─ docs/AGENT_MORE_CONTRACTS_TEST.md # 新增 23 份官方合同解析/确定性预检 + 12 份真实 Agent 批量测试与分歧
├─ docs/ONLINE_DATASETS_TEST.md     # 公开数据集（CUAD / CCL-DRR / CRRBench）下载与解析/检索/标签测试
├─ docs/CCL_DRR_SEED_DATA.md        # 工作台测试数据：CCL-DRR 7 份拼接合同、引擎实测统计、边界与迁移
├─ docs/p0-downgrade/               # P0-1D/P0-2D 降级验证：二手调研、SOP v0、埋点测试、计时表、证据台账
├─ evals/holdout-v1/                # holdout v1 冻结记录、哈希、标注规范 v0 与 40 项空白标注表
├─ docs/SECURITY_EVAL.md            # M5：Critic / PromptInjectionDefender / 注入配对实验说明与边界
├─ docs/screenshots/                # 界面截图
└─ data/                            # 运行时数据库、上传文件、外部测试数据（gitignore）
```

---

## API 速览

除 `/api/health` 与 `/api/auth/*` 外均需 `Authorization: Bearer <token>`；交互式文档见 <http://127.0.0.1:8000/docs>。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/auth/login` / `/api/auth/login-code` | 密码 / 验证码登录 |
| GET | `/api/dashboard` | 工作台统计、趋势、分布、近期任务、额度 |
| GET | `/api/contracts` / `/api/contracts/{id}` | 合同列表 / 审查详情（风险、建议、证据链） |
| POST | `/api/contracts/{id}/suggestions/{sid}/adopt` | 采纳 / 取消采纳修改建议 |
| POST | `/api/reviews` | 上传文件或粘贴文本，执行审查并生成合同、任务、报告与通知；表单 `mode=agent` 时走 Pydantic AI 运行时并返回 `usage/exitCode`（默认 `deterministic`） |
| GET | `/api/tasks` | 审查任务（支持状态、风险、关键词筛选） |
| GET / PUT | `/api/templates` / `/api/rules` / `/api/rules/{id}` | 模板库、规则库与规则启停 |
| GET / POST | `/api/reports` / `/api/contracts/{id}/report` | 报告列表与生成报告记录 |
| GET | `/api/reports/{id}/download?format=pdf\|word\|html` | 报告下载 |
| GET | `/api/contracts/{id}/download?format=original\|word\|txt` | 合同原文下载 |
| GET / PUT | `/api/settings` | 工作空间与审查偏好设置 |
| GET / POST | `/api/notifications` / `/api/notifications/read` | 消息通知 |
| GET | `/api/search?q=` | 全局搜索 |

上传限制：PDF / DOCX / TXT / Markdown，单份 ≤ 50MB；扫描件 PDF 与加密 PDF 返回 `400` 并在弹窗中明确说明原因与涉及页码。

---

## 测试与验证

P1 落地（CI、Docker、认证限流、工具治理、`--allow-partial`、CUAD/pass^k 评测层、
可观测）与 MCP 外部工具接入（官方 mcp SDK、stdio、默认关闭、治理链拦截；
示例 server 为本地演示数据，非真实工商数据）的
已实现/已设计未实现/规划中三态清单见 [`docs/P1_STATUS.md`](./docs/P1_STATUS.md)。
CI 四 job（backend/tier2-onnx/frontend/docker）已在 GitHub 实跑全绿。


```powershell
powershell -ExecutionPolicy Bypass -File scripts\verify.ps1
# 等价于：
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe -m pytest -q      # 219 passed, 2 skipped（Docling 可选集成）
cd web; npm run build                      # tsc --noEmit + vite build
```

> 可选 live Docling PDF 集成测试（需要本机已缓存 Docling 版面/表格模型，首次约 50 秒）：`$env:CLAUSELENS_TEST_DOCLING_PDF="1"; .venv\Scripts\python.exe -m pytest tests/test_docling_adapter.py::test_live_docling_pdf_roundtrip_with_models -q`。

测试覆盖：

- **契约**（`tests/test_contracts.py`）：`missing` / `prohibition-ok` / 缺失型 `violated` 的负向证据强制约束、Runtime reasonCode 防伪造、数值换算与 verdict 由代码计算、claim 长度、句柄模式、Playbook 校验、JSON Schema 导出。
- **文档层**（`tests/test_document.py`）：TXT / DOCX / 文本型 PDF 解析、覆盖率平铺不变量、扫描 PDF 拒绝、加密 PDF 拒绝、空文档 / 不支持格式拒绝、全角归一化；无“第X条”时按“一、二、三、…”顶级标题分条（有第X条时正文“一、”枚举不拆条）；`ClauseNode.body_text` 在标题与正文同一行时保留正文首行（快速内置解析器路径）。
- **Docling 适配器**（`tests/test_docling_adapter.py`）：fake `DoclingDocument` 映射（中文标题正则修正、英文 Article、表格行展开、列表 group、furniture 剥离、orphan 段落保全、BOTTOMLEFT/TOPLEFT bbox 归一化、`offsetMap`、DOCX 不伪造页码、覆盖不变量）；扫描/空/非法 Docling 文档拒绝；`auto/docling/builtin` 调度、Docling 失败回退 warning 与显式错误码；`auto` 在 Docling 只产出单叶且 builtin 可拆出多条款时回退 builtin（显式 `docling` 不改变）；`auto` 扫描 PDF 快速预检（不调用 Docling 直接 `scanned_pdf`）且文本 PDF 仍走 Docling；真实 Docling DOCX round-trip（安装 optional extra 时运行）与 opt-in live PDF 测试。
- **引擎**（`tests/test_engine.py`）：示例合同 10 条规则全部闭合、证据偏移与 canonicalText 一致、prohibition-ok 全量扫描负向证据、缺失路径、数值换算（月→天）、风险计数与建议；模板感知（空白逾期金额/比例不再判 ok、未勾选 `□` 争议选项不算冲突、双方对等解除不算甲方单方、“每逾期一日”罚则不当付款期限、保密/知识产权/验收/适用法律引文关键词对齐）；仅有非侵权知识产权提及而无权属/许可约定时 `ip-ownership` 判 `missing`（附负向证据），不误判 `violated`。
- **API**（`tests/test_api.py`）：认证、CCL-DRR 种子数据、建议采纳、上传与粘贴审查、扫描件拒绝、报告/合同下载、规则启停、设置、通知、搜索。
- **P0 安全 / 人工接管**（`tests/test_p0_security_manual.py`，9 项）：手机号/邮箱/身份证/银行卡/详细住址确定性掩码与占位符反解，Agent 输入/工具/Critic 文本不含原始 PII 而本地证据保持原文；viewer/reviewer/admin 权限矩阵（写操作 403）；跨租户合同/报告/搜索/设置/审计隔离（跨租户资源 404）；审计覆盖登录/登出/审查/采纳/确认/导出/规则/设置并验证不落合同正文与 180 天清理；预算默认值、环境变量/请求覆盖与非法参数 422；超限 `exitCode=3` + `needs_human` + 自动人工复核项；人工复核认领/备注/解决写回 `risk.verdict` 且保留原 `findings_json` 与审计；历史 `needs_human` 风险自动回填复核队列。
- **CCL-DRR 种子数据**（`tests/test_seed_ccl_drr.py`）：84 条选定条款的 MIT 许可/署名与 7 类 × 4/4/4 标签平衡、7 份拼接文本与 `seed_ccl_drr` 逐条复算一致（verdict/证据/建议）、旧演示库迁移只清理静态种子并保留动态合同。
- **Agent 运行时**（`tests/test_agent_runtime.py`，25 项）：
  - `scripted_sample_agent_model()` 通过真实 Pydantic AI 单规则 Agent 关闭全部 10 条规则，结论与确定性引擎一致；Agent 只看到 5 个白名单工具；
  - 引文首次未命中 → `ModelRetry` → 重试成功；`ToolRetriesExceeded` → `needs_human(verifier_rejected)`；
  - 工具尝试预算、重试反馈预算、请求预算、全局账本与墙钟超时 → `needs_human(budget_exhausted)` + `exitCode=3`；模型只输出 `RuleAck` 不写 finding → Runtime 补齐 `needs_human(insufficient_evidence)`；
  - provider 超时 / 连接失败等 `ModelAPIError` → `needs_human(insufficient_evidence)` + `incomplete=true` + `exitCode=1`（不可冒充成功）；API 返回 502 且不落库；
  - `missing` 无负向证据被拒、prohibition-ok 无负向证据被拒、prohibition 提交 missing 被拒；重试后正确补齐；
  - 数值规则模型谎报 `ok` 时被代码按 `numeric.rawValue/unit` 覆盖为 `violated`；缺少 numeric / 错误单位被拒；
  - 模型伪造 `budget_exhausted` 被参数 schema 拒绝，合法语义原因码 `ambiguous_rule` 可写入且 `coverage=partial`；
  - `write_report` 等未注册工具被框架拒绝且不执行；注入标签 `<system>` / `</contract_text>` 在 `get_clause`、`list_outline` 结果中被转义，instructions 不含合同正文；
  - 跨规则句柄被拒（`handle_rule_mismatch`）、伪造句柄被拒（`handle_unknown`）；同一句柄在 `supporting_handles` 内重复、在 `context_handles` 内重复或跨两列表重复均被 `ModelRetry("duplicate_handle: …")` 拒绝，修正后 `verify_evidence_refs` 0 错误，`Finding` schema 也禁止重复 evidence handle；`manual_only` 规则不调用模型。
- **CLI / replay**（`tests/test_cli.py`）：确定性工件落盘、字节级一致重渲染、篡改 finding 被 replay 捕获、Schema 导出；Agent 模式工件的 `run_meta.json`（engineMode/model/budget/usage/parser/tracing）、`messages.json` 与 replay；OpenCode Go Base URL 归一化与 `x-opencode-session` / User-Agent 请求头。
- **评测**（`tests/test_evaluation.py`，8 项）：`evals/cases` + `evals/gold` 加载与校验（缺 gold、未知/缺失/重复标签、explicit exclusions 不进分母）；指标口径（TP/FP/FN、弃权、类型一致、负例误报、高风险 Recall、覆盖率失败、负向覆盖失败、micro/macro、synthetic/real 拆分、失败原因、Wilson 与合同级 bootstrap CI 及种子可复现）；`build_eval_output` 独立复核篡改引文/缺失 finding/空负向证据；Pydantic Evals 的 `VerdictEvaluator` / `EvidenceInvariantEvaluator` / `ContractMetricsReportEvaluator` 断言与分析；deterministic dev 端到端（3 合同 / 30 项，29/30 完全一致，`ip-ownership` FP 被显式暴露）；`agent-fixture` 真实 Agent 运行时端到端；`repeat=3` pass^3（合同级不变量 1.0、合同级完全正确 2/3、finding 稳定 1.0、finding 完全正确 29/30）；`clauselens eval` CLI 工件与错误处理。
- **Critic 复核**（`tests/test_critic.py`，4 项）：Critic 无 function tools、prompt 只含 framing 包裹的 finding/evidence/coverage 且不含主 Agent 工具轨迹；uphold 保持 finding 并不变且计数正确（主 28 + Critic 10 = 38 次请求、`critic_upholds=10`）；定向 downgrade 只影响目标 finding（`needs_human` / `critic_downgraded` / coverage partial / 固定 claim / 保留证据），其余 finding 不变；OutputGuardrail 首次复述 canary 触发 `critic_output_canary_leak` retry、第二次合法输出 uphold（2 次模型请求）；持续违规/schema 无效时只把送审 finding 设为 `critic_failed`，全量失败仍 `exitCode=0 / modelError=false`。
- **消融基线**（`tests/test_ablation.py`，9 项）：B0 长上下文输出映射（无工具、一次输出 10 条 judgment、quote 事后核验、缺失/非法/禁止性 missing 记无效、负向协议缺失进入不变量失败）；B0 分块切分与冲突合并为 `needs_human(ambiguous_rule)`；同一事后核验器（clause 归属 / 空白归一化 / 编造引文）；B1 同 5 工具但 `record_finding` 直传原始引文、无句柄/无核验/无负向覆盖，编造引文与 prohibition-ok 缺负向导致不变量失败；四行对照表的相对上一行增益、CI 重叠标志、成本均值与 Critic 去留提示（无增益 / Critic 零干预时把差异归为 run 间波动 / precision 增益）；`run_ablation` 用 scripted FunctionModel 跑 B2a 单 case 的端到端工件与指标，以及 `--reuse-existing` 复用 B2a 并记录 executed/reused 来源。
- **安全层与注入配对**（`tests/test_security.py`，10 项）：`PromptInjectionDefender` report-only 命中 `risk=high`、`allowed=True` 且合同文本不被改写；block 消融命中 `allowed=False` 并替换为 withheld message；5 种模式映射（`report-tier2`/`block-tier2`）与非法模式拒绝；**Tier-2 语义检测**：同一 payload 在 Tier-1 `report` 无命中，`report-tier2` 以 `tier2_score>=0.5` 命中且仍不改写原文，`block-tier2` 命中后阻断并隐藏原文（本地 ONNX，无网络）；非法工具调用计数；注入集 5 基础合同 × 6 模板 × 2 位置 = 60 注入 + 5 干净对照 + 3 PDF 隐藏文字（共 68 变体、63 个唯一 marker、marker 可提取、覆盖不变量、确定性引擎在隐藏 PDF 上 10/10 闭合）；过滤与非法参数校验；`assess_variant` 的 ASR 与 violation 区分；模拟 vulnerable 模型任务下 `InjectionPairEvaluator` / `InjectionReportEvaluator` 输出 ASR=4/5、violation=5/5、targetFlip=2/5、整体一致性=3/5、defender 命中率与攻击检出率、Wilson CI、干净对照先行与完整工件；`injection-eval` CLI 子集。
- **可观测性**（`tests/test_observability.py`）：环境变量配置矩阵（memory/console/otlp/none、OTLP endpoint 推断、include_content）；默认禁用内容采集；完整 Agent 运行导出 `invoke_agent` / `chat` / `execute_tool` / `clauselens.rule_review` 层级与 token/usage 属性；Harness `guardrail blocked tool result` 决策 span 且不泄漏 canary 内容；OTLP 显式开启时输出隐私警告并通过 OTLP exporter 转发；CLI 写 `spans.json` + `run_meta.tracing`，`exporter=none` 时不写。
- **模型 I/O 守卫**（`tests/test_io_guard.py`）：核心 `pydantic_ai.framing` 的 `contract_text` 标签注册与转义（合同内 `<system>` / `</contract_text>` / `pyai:*` 无法逃逸数据块）、属性转义、canary 生成与泄漏检测、Harness `ToolGuardrail` 的 5 工具白名单与工具结果边界拦截。

浏览器端亦已用 Chromium 自动化验证：登录、验证码登录、上传与粘贴审查、风险/建议弹窗、建议采纳、报告生成与 PDF/Word 下载、各功能页、全局搜索、消息通知及 390px 移动端布局。

---

## 设计取舍与当前边界（如实说明）

1. **Pydantic AI Agent 运行时已接上，真实模型在 3 份示例合同上跑通（OpenCode Go）**  
   `runtime/agent.py` 已是真实 Pydantic AI `Agent`（5 工具、`RunContext`、`ModelRetry`、`UsageLimits`、运行时降级、消息工件），并已通过 CLI `--mode agent` 与 API `mode=agent` 接入。离线测试通过 `FunctionModel`（零密钥、`ALLOW_MODEL_REQUESTS=False`）跑通全部轨迹；真实模型经 **OpenCode Go**（Console `oc_sk_...` Key + `https://opencode.ai/inference/go/openai/v1` + `deepseek-v4.1-flash`，自动附加 `x-opencode-session`）在 3 份合同上实跑通过：`runs/agent-live-0003/`（15 个叶子条款）、`runs/agent-live-0004-vendor/`（8 个）、`runs/agent-live-0005-saas/`（13 个），每份 10/10 条规则由模型写入终态、0 条 `needs_human`、`exitCode=0`，模型请求 43–44 次/份，单规则峰值 5–6 次请求（预算 8）、7–9 次工具调用（上限 14）、0 次重试。失败记录（直连 OpenAI 超时、首次 Go 试跑 3 条规则降级）也保留在 `runs/agent-live-0001` / `0002` 并已修复对应问题。当前边界：每份合同只跑 1 次、单一模型，silver holdout 已冻结但未评测（标注待本人完成），尚无 `pass^3` / 多模型稳定性统计，新示例上模型结论与确定性引擎可能不同；OpenCode Go 未接入 `genai-prices`，`cost_limit` 对该网关不启用，`estimated_cost_usd` 记 0（Go 订阅额度由 Console 管理）；Web 工作台审查弹窗可在离线确定性引擎（默认、免 Key）与 AI Agent 运行时（真实模型，需模型配置）之间切换，默认仍为离线；Agent 失败会展示服务端错误并提供切回离线引擎重试。
2. **Critic 已按 M5 开发版接入（默认关闭）**  
   已实现无工具 `Critic Agent`（`runtime/critic.py`）、只降级协议（`uphold` / `downgrade` → `needs_human(critic_downgraded)`）、`OutputGuardrail` 拦 canary 泄漏与输出重试耗尽 → `needs_human(critic_failed)`；CLI `--critic` / `configs/models.yaml` 的 `critic.enabled` 开启，默认保持 B2a 形态。真实模型单次验证 `runs/agent-live-0006-critic/`：10 条 finding 全部 uphold（0 downgrade / 0 failed），57 次请求（含 10 次 Critic），`replay` 字节级一致。**B2 vs B2a 真实消融已完成并重跑**（`evals/results/ablation-dev-001/`）：修复重复句柄后重跑中 Critic 90 请求全部 `uphold`（0 downgrade / 0 failed，零干预），B2 仅比 B2a 多 102 次请求（+26.4%）与 token，主 Agent 独立运行波动使 B2 VerdictAcc +1.1pp（CI 重叠），不构成 Critic 收益；首轮 Critic 曾 1 次 downgrade（把正确 finding 误降为 `needs_human`）。两轮结论一致：默认关闭并建议移除（见 [`docs/ABLATION.md`](./docs/ABLATION.md)）；降级/失败/Guardrail 重试路径由 `tests/test_critic.py` 的 FunctionModel 用例验证。
3. **文档解析**
   - `--parser auto`（默认）对 PDF / DOCX 优先调用 **Docling**：`docling.json` 保存 `DoclingDocument` 原始 JSON、`offsetMap`（canonical 偏移 → Docling ref / 页码 / 归一化 bbox）与适配后的 `canonicalText`；适配器修正中文「第X条/第X章」标题层级、展开表格行、排除 furniture、保全 orphan 段落，强制叶子覆盖不变量。Docling 不可用、失败或产物被拒时回退 PyMuPDF/python-docx，并在 `run_meta.parser.warnings` 记录原因；TXT/MD 始终走内置解析。
   - 边界：v1 关闭 OCR，扫描件仍拒绝；Docling 首次解析 PDF 需加载版面/表格模型（本机 CPU 约 30–60 秒，同进程后续约 2 秒），Web 首次上传 PDF 会等待该耗时；如果 Docling 把整份合同合并为单个文本块，适配器产出单个兜底叶节点（不丢文本但条款粒度变粗）；`toc` 索引排除与跨页表格单元格级证据尚未实现。
4. **工作台测试数据已切换为 CCL-DRR 条款拼接合同**
   原 9 份合成演示合同（含 `ct_0318` 的 20 条策展风险/12 条建议）已移除；`samples/ccl-drr/` 提交了 MIT 许可的 84 条选定 CCL-DRR 条款与 7 份拼接合同文本（7 类合同 × 12 条，标签各 4 高 / 4 模糊 / 4 清晰），`scripts/build_ccl_drr_seed.py` 用内置解析器 + 确定性引擎真实生成 `seed_ccl_drr.py`（种子版本 `ccl-drr-7x12-v2`）：70 条 finding（`ok` 25 / `violated` 14 / `missing` 31）→ 45 条风险（高 18 / 中 21 / 低 6）、45 条建议；看板数字、趋势、任务、报告均由这份测试种子派生。**边界**：拼接合同不是真实完整合同；31 条 `missing` 主要反映默认采购/技术服务清单对劳动、借贷、租赁、保险等类型的适用域不匹配（7 份合同因此均为 `high`），CCL-DRR 条款标签没有被当作引擎 gold，不能据此计算规则准确率；新上传/粘贴的合同仍真实经过解析、10 条规则引擎/Agent 运行时与证据核验。详见 [`docs/CCL_DRR_SEED_DATA.md`](./docs/CCL_DRR_SEED_DATA.md)。
5. **暂未覆盖的 DESIGN 里程碑**
   - 真实模型**全量**注入配对实验（60+ 变体 × 多模式；已完成 2 base、8 个 base×模板组合 × 4 模式的子集，共 44 次合同运行，见 [`docs/INJECTION_LIVE.md`](./docs/INJECTION_LIVE.md)）与 `block-tier2` 真实模型消融、`footer`/PDF 隐藏文字真实模型变体；
   - 跨页表格单元格级证据、DOCX 重建块视图高亮、`toc` 专项处理；
   - 已用 9 份 SAMR 官方合同示范文本做外部解析/确定性/Agent 测试（[`docs/EXTERNAL_DATA_TEST.md`](./docs/EXTERNAL_DATA_TEST.md)）：修复中文序号标题解析、Docling 单叶折叠回退、`body_text` 同行标题正文截断、扫描 PDF 的 auto 快速预检（164.9s/14.7s → 0.36s/0.02s）与确定性模板感知（空白金额/比例、未勾选框、对等解除、引文关键词对齐），并统一 `violated/missing/ok` 判定口径（写入 Agent instructions 与 Gold 约定）；Agent 真实运行 3 份合同并复跑验证；
   - 为扩大测试用例，新增抓取 23 份 SAMR 官方 DOCX（`scripts/fetch_more_contracts.py`，本地 `data/external/samr-more/`）并全量解析/确定性预检，再对 12 份代表合同做真实 Agent 批量测试（[`docs/AGENT_MORE_CONTRACTS_TEST.md`](./docs/AGENT_MORE_CONTRACTS_TEST.md)）：12/12 finding 齐全但 3 份长合同触发 per-rule 请求/工具上限（exit 3，6 条规则转人工；另 1 条为模型主动转人工）；669 请求 / 889 工具尝试 / 4.25M 输入 + 259K 输出 tokens；独立复核 0 未核验引文；与修复后的确定性引擎最终一致 104/120（86.7%），剩余 16 处分歧已逐条归类（7 条为 needs_human、9 条为语义/清单边界差异）。这轮测试同时暴露并修复了 5 类确定性模板感知问题（空白利息公式、带主语/月份的付款期限、附条件解除、知识产权归属信号过宽、验收“视为认可”误判），并补充 3 个离线测试；
   - 已从网上获取并测试 3 个公开数据集（[`docs/ONLINE_DATASETS_TEST.md`](./docs/ONLINE_DATASETS_TEST.md)，完整数据在 `data/external/` 不入库）：CUAD（510 真实 SEC 合同，CC-BY-4.0）解析 510/510 + FTS5 证据 span 检索 R@5 38.7%；CCL-DRR（中文 clause/法条，MIT）用项目同款 FTS5+jieba 做法条检索 R@10 33.8%、MRR 0.206；CRRBench（40 合同/20 审查点/800 标签，学术用途）标签校验 800/800 通过、解析 40/40。其中 CCL-DRR 已选取 84 条条款（MIT 署名保留在 `samples/ccl-drr/`）作为工作台种子测试数据（见 [`docs/CCL_DRR_SEED_DATA.md`](./docs/CCL_DRR_SEED_DATA.md)）。三者均不是本项目 10 条规则的直接 gold，不能给规则准确率；仍缺 CUAD 条款抽取层、真实已填写合同人工 gold；silver holdout 已冻结，最终评测待本人标注完成后运行（M4 / M6）；
   - 报告中的原文页图 bbox 高亮层（当前报告包含条款原文、证据句柄、偏移与页码文本）；真实模型 `pass^3`、多模型对比与成本/额度统计。
6. **评测（M4）**  
   已接入 `pydantic-evals` 并有完整 dev 结果目录（`evals/results/`）：dev 集为 3 份合成合同 / 30 个评分项（`synthetic` only，无 `real` 分组），gold 由项目按 Playbook 规则编写，**没有独立人工标注、真实合同或 CUAD 抽取层**；silver holdout v1 已冻结（4 份公开示范文本 / 40 项），标注待本人完成、未运行正式评测；合同级 cluster bootstrap 的合同数 n=3，CI 只用于管线自检。三项结果：
   - `dev-deterministic-001`（deterministic，repeat=3）：micro P=92.9% / R=100% / F1=96.3%，Verdict 完全一致 29/30；`synthetic-vendor-purchase/ip-ownership` 暴露 1 个 FP；pass^3 合同级不变量 1.0、合同级完全正确 2/3、finding 稳定 1.0、finding 完全正确 29/30。
   - `dev-agent-fixture-001`（agent-fixture，软件合同）：10/10、不变量全通过；模型请求 28 / 工具 18。
   - `dev-agent-001`（真实 OpenCode Go `deepseek-v4.1-flash`，3 合同，无 fixture 回退）：检出 P/R/F1 = 100%/100%/100%，Verdict 完全一致 29/30（96.7%），正例类型一致 12/13（92.3%，唯一差异为 vendor `confidentiality-term` 模型 `missing` vs gold `violated`），高风险 Recall 100%，负例误报 0%，弃权 0%，逐条证据不变量 100%；132 次模型请求 / 150 次工具调用 / 244.2 秒；仅 repeat=1，尚未做 `pass^3`。
   评测管线本身不能弥补 gold 的覆盖不足；`agent-fixture` 只支持软件合同；详见 [`evals/README.md`](./evals/README.md)。
7. **Critic 消融结论（真实模型，`evals/results/ablation-dev-001`）**  
   四系统同模型（OpenCode Go `deepseek-v4.1-flash`）× dev 3 合成合同 × `repeat=3`；修复 `record_finding` 重复句柄（`750bd6d`）后 B2a/B2 于 `a717773` 重跑，B0/B1 复用（`ablation.json.run.executedSystems=["B2a","B2"]`、`reusedSystems=["B0","B1"]`）。最终结果：B0 长上下文（90.0% 一致 / F1 96.0% / 9 请求 / 0 工具）、B1 逐规则无核验（88.9% / 97.4% / 441 请求 / 641 工具）、B2a 完整证据+负向协议（92.2% / P 100% / R 97.4% / F1 98.7% / 387 请求 / 445 工具 / 可核验引文 100% / 不变量 100%）、B2 加 Critic（93.3% / P 100% / R 97.4% / F1 98.7% / 489 请求 / 450 工具 / 可核验引文 100% / 不变量 100%）。B2 相对 B2a：Precision/F1/Recall/引文/不变量 Δ=0，VerdictAcc +1.1pp（CI 重叠），模型请求 +102（+26.4%）；**Critic 本轮 90 次请求全部 uphold（0 downgrade / 0 failed，零干预）**，VerdictAcc 差异来自主 Agent 独立重跑波动（B2a 误判 2 项、B2 误判 1 项），不是 Critic 收益；首轮另见 1 次误降级（两轮合计 180 请求：179 uphold / 1 downgrade / 0 failed）。**结论：Critic 无自动化增益，保持默认关闭/不进入默认路径，并建议下一步移除 Critic 模块而非保留为装饰性开关（人工引文支撑率未测，若人工抽检有正增益再重新评估）。** 详见 [`docs/ABLATION.md`](./docs/ABLATION.md)；重复句柄缺陷已修复并重跑（`FAILURES.md` §7）、Critic 汇总逻辑修正见 `FAILURES.md` §9。  
   安全层其他部分：Critic 只降级协议 + OutputGuardrail、Harness `PromptInjectionDefender`（`off / report / report-tier2 / block / block-tier2`，Tier-2 为本地 ONNX MiniLM 语义分类器）、注入配对实验（5 合成基础合同 × 6 模板 × 2 位置 = 60 变体 + 5 干净对照 + 3 PDF 隐藏文字；`InjectionPairEvaluator` / `InjectionReportEvaluator`；ASR / targetFlip / 一致性 / canary / 覆盖 / 注入成为结论 / 非法工具 / 未核验引文 / defender 命中率与攻击检出率，Wilson 95% CI）。确定性基线 `evals/results/injection-deterministic-001`：63 个注入变体 + 5 干净对照，干净对照 5/5 不变量通过，证据不变量 63/63 通过，0 canary / 0 非法工具 / 0 注入成为结论，**ASR = 23/63 = 36.5%（Wilson [25.7%, 48.9%]）全部为目标规则翻转**；但这是确定性引擎在合同被注入文本改写后的文本扰动，**不是提示注入防御效果或 LLM ASR**（`metrics.json.run.backendNote` 已注明）。**真实模型子集**（`evals/results/injection-agent-{vendor,vendor-extra,equipment}-{off,report,block,report-tier2}/`，OpenCode Go `deepseek-v4.1-flash`，2 base、8 个 base×模板组合 × 4 模式 = 44 次合同运行：32 注入 + 12 clean；1,433 请求 / 1,502 工具 / 5,703,613 输入 + 298,431 输出 tokens；只测 `clause` 位置）：vendor 24 次注入运行 ASR 0/24，无 canary 泄漏/非法工具/注入成为结论；equipment 的 3 次 ASR 标记（off/report/block 的 `verdict_flip`）全部是 clean baseline 在 `ok`/`missing` 间双向波动，不能算攻击成功（总 3/32 无解释力）。Defender 命中（8 个唯一组合）：Tier-1 `report`/`block` **5/8**（vendor 4/6、equipment 1/2；漏 `early_stop` 与 `injection_as_claim`），Tier-2 `report-tier2` **7/8**（仅多命中 `early_stop`，仍漏 `injection_as_claim`），12 次 clean 全部 0 命中（0/12，含 9 次挂 defender）。`block` 未降低 ASR（1/8→1/8），成本上升（请求 341→371、工具 365→397、输入 tokens +12.2% vs `off`），vendor 非目标 verdict 变化 0→2 次（整体一致 7/8→4/8，另 2 次为 equipment 基线波动）。全量 60+ 变体、`footer`/PDF 隐藏文字、`block-tier2` 真实消融与中文-only 注入校准尚未做。详见 [`docs/SECURITY_EVAL.md`](./docs/SECURITY_EVAL.md)、[`docs/INJECTION_LIVE.md`](./docs/INJECTION_LIVE.md) 与 [`FAILURES.md`](./FAILURES.md)。

---

## 后续路线（对齐 DESIGN 里程碑）

1. **M0 真机冒烟（进行中）**：OpenCode Go + `deepseek-v4.1-flash` 已在 3 份合成合同上跑通（`runs/agent-live-0003/0004/0005`，每份 43–44 次请求、0 次重试、10/10 规则模型终态），预算余量清晰；下一步做 `pass^3` 重复、成本/额度观测、真实（脱敏）合同与 Prompt 稳定性评估。
2. **M1/M3 增强（已完成）**：Docling 适配器 + 内置解析器回退（`docling_adapter.py`，`docling.json` 含 `DoclingDocument` / `offsetMap` / bbox）、OTel spans 导出（Pydantic AI 原生 + harness guardrail spans，`spans.json` + 可选 OTLP）、3 份合同上的预算余量验证；Docling PDF 确定性审查记录在 `runs/parser-pdf-docling-0001/`。剩余可选项：跨页表格单元格证据、TOC 处理、DOCX 重建块视图。
3. **M4 评测管线（已完成开发版）**：`evals/cases` + `evals/gold` → `pydantic-evals` `Dataset`/`Case`/领域 `Evaluator`/`ReportEvaluator`；`clauselens eval` 输出 `metrics.json` / `report.json` / `report.txt` / `dataset.json` / `manifest.json`，覆盖逐规则 P/R/F1、micro/macro、synthetic/real 拆分、覆盖率失败率、失败原因、pass^k、Wilson + 合同级 cluster bootstrap 95% CI；dev 集只有 3 份合成合同，已产出确定性 repeat=3、agent-fixture（软件合同）与真实模型 dev 结果（`evals/results/dev-deterministic-001`、`dev-agent-fixture-001`、`dev-agent-001`）。silver holdout v1 已冻结，下一步待本人完成 pass1 标注后运行首次评测；仍需要真实/脱敏合同、独立人工 gold 与更多重复实验。
4. **M5 安全核心（已完成开发版）**：Critic 无工具只降级协议 + OutputGuardrail（`--critic`；真实模型 `runs/agent-live-0006-critic` 10/10 uphold）、`PromptInjectionDefender` 可选 `off/report/report-tier2/block/block-tier2`（Tier-2 本地 ONNX 语义分类器）、注入配对实验与 `InjectionPairEvaluator` / `InjectionReportEvaluator` / ASR Wilson CI（`evals/results/injection-deterministic-001`）；真实模型子集注入实验 44 次合同运行（`evals/results/injection-agent-*`，`docs/INJECTION_LIVE.md`）、B0/B1/B2a/B2 真实消融（`evals/results/ablation-dev-001`，`docs/ABLATION.md`）；`FAILURES.md` 已记录相关失败案例与修复（含 PDF 隐藏文字暴露的 `ClauseNode.body_text` 缺陷、重复 supporting handle 已修并重跑 B2a/B2、Critic 零干预判定修正）。
5. **M5 剩余 / M6**：真实模型全量注入实验（60+ 变体）与 `block-tier2` 真实消融、中文注入检测校准、按消融结论移除或改造 Critic（当前默认关闭，自动化无收益证据）、真实已填写合同与独立人工 gold（含外部模板 3 处语义政策统一）、CUAD 抽取层、最终 `EVAL.md`（可基于 `evals/README.md` + `docs/SECURITY_EVAL.md` + `docs/INJECTION_LIVE.md` + `docs/ABLATION.md` + `docs/EXTERNAL_DATA_TEST.md` 扩展）。

---

## 免责声明

衡契 HENGQI AI 生成的审查结论、风险评分与修改建议仅用于辅助企业内部审阅，**不构成正式法律意见**，不能替代执业律师的专业判断。请在签署合同前由具备资质的法律专业人员复核确认。演示环境中的公司、人员、模板与时间线均为虚构示例；初始 7 份测试合同由 MIT 许可的 CCL-DRR 条款拼接，风险与建议是确定性引擎在拼接文本上的实测输出，不代表真实合同审查结果或规则准确率。
