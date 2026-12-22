# 衡契 HENGQI AI · ClauseLens（条款透镜）

> **让每一份合同，经得起推敲。**  
> 一个能读懂合同、对照审查清单逐条检查、每条结论都带可回链原文证据的合同审阅工作台。

本项目同时落地了两份输入：

- **产品界面**：`衡契 HENGQI AI` 深色合同审查工作台（登录、工作台、合同详情、合同审查、审查任务、模板库、风险规则库、报告中心、设置与帮助中心），按设计稿还原并可直接交互。
- **审阅内核**：`ClauseLens v0.4.1` 的证据契约、10 条原子审查规则、证据句柄、确定性查询族与负向证据、覆盖不变量、可回放工件与离线报告导出。
- **Agent 运行时（P0 已接上）**：基于 **Pydantic AI V2** 的逐规则有界 `Agent`，挂载且仅挂载 5 个工具（`list_outline` / `get_clause` / `search_clauses` / `quote_clause` / `record_finding`），带 `RunContext` 依赖注入、`ModelRetry` 纠错、`UsageLimits` 预算、运行时降级与 `messages.json` 轨迹；默认搜索为 SQLite FTS5 + jieba BM25，工具文本走 `framing.wrap` + Harness `ToolGuardrail`。

> 设计基线见 [`DESIGN.v0.4.1.md`](./DESIGN.v0.4.1.md)。当前版本包含完整工作台、离线确定性引擎（Web 默认，零密钥可复现）以及已接通的 **Pydantic AI Agent 运行时**（CLI `--mode agent` 与 API `mode=agent`）。Agent 调用的离线轨迹回归全部通过 `FunctionModel` 固化；真实 provider 调用只需配置对应 API Key（本轮环境未提供 Key，实时冒烟待补，见下文）。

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
| 条款树覆盖 | 叶子节点 `span` 连续平铺 `canonicalText`，无空洞、无重叠（测试强制） |
| 回放契约 | `clauselens replay` 不调用模型，只校验工件 schema / 证据偏移 / 规则完整性，并重渲染报告；字节级一致时 `byteIdentical=true`，否则输出结构化差异 |
| 报告渲染 | 纯函数渲染：Jinja 风格 HTML、ReportLab PDF（内置中文 CID 字体，无外部字体文件依赖）、python-docx Word；包含证据句柄与负向证据说明 |
| 模型 I/O 控制原语 | `runtime/io_guard.py` 注册 `pydantic_ai.framing.contract_text` 标签并转义不可信合同文本；封装 Harness `ToolGuardrail` 做 5 工具白名单与工具结果 canary / 长度拦截；canary 生成与工件泄漏断言 |
| Pydantic AI Agent 运行时 | 每条规则创建独立 `Agent[RuleDeps, RuleAck]`；`output_type=RuleAck` 只表示收尾；工具经 `@agent.tool(retries=2)` 注册；外层 Runtime 负责规则顺序、全局账本、终态补齐与退出码 |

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
| 工件与消息 | Agent 模式写出的 `findings.json / clause_tree.json / docling.json / report_context.json / report.html / render_manifest.json / run_meta.json` 与确定性模式同构；`run_meta.json` 记录 `engineMode=agent`、模型与参数、预算、usage（`model_requests / tool_successes / tool_attempts / model_retry_feedbacks / provider_retries / input_tokens / output_tokens / estimated_cost_usd / wall_time_ms`）；`--save-messages` 写出 Pydantic AI `ModelMessagesTypeAdapter` 序列化的 `messages.json` |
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

示例合同 [`samples/software-development-service.txt`](./samples/software-development-service.txt) 上：共 10 条规则闭合，识别 20 项预置风险条款的展示用示例合同（`ct_0318`）与引擎实测示例（5 项风险：2 高、2 中、1 低，评分 88）均开箱可复现。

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

首次启动会自动在 `data/hengqi.db` 初始化种子数据；删除 `data/` 目录即可恢复初始演示状态。

---

## 命令行（CLI）

```bash
# 启动 API + 工作台
clauselens serve --port 8000

# 离线确定性审查（默认，零 API Key）
clauselens review samples/software-development-service.txt --out runs/0007/

# Pydantic AI Agent 审查（真实模型，需对应 provider 环境变量；模型可在 configs/models.yaml 修改）
clauselens review samples/software-development-service.txt --mode agent --out runs/agent-0007/ --save-messages

# 不调用模型，只校验工件并重渲染报告（两种模式的工件都适用）
clauselens replay runs/0007/ --out runs/0007/report/

# 导出 Finding / 证据 / Playbook / 运行工件 JSON Schema
clauselens schemas --out schemas/
```

未安装为可执行脚本时，用 `.venv\Scripts\python.exe -m clauselens <command>` 等价调用。

### Agent 模式配置与实跑

`configs/models.yaml` 固定默认模型字符串、模型参数与预算（`temperature: 0`、`max_tokens: 4096`、`maxLlmCallsPerRule: 8`、`maxToolCallsPerRule: 14`、`maxToolAttemptsTotal: 24` 等）；`--model` 或环境变量 `CLAUSELENS_MODEL` 可覆盖模型。模型名称直接交给 Pydantic AI（如 `openai-chat:gpt-4.1-mini`、`anthropic:claude-...`）。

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

- **运行记录（真实模型）**：OpenCode Go（`deepseek-v4.1-flash`）实跑通过——10 条规则终态（5 ok / 4 violated / 1 missing）、0 项 needs_human、识别 5 项风险（2 高 / 2 中 / 1 低、评分 88）、模型请求 44 次、工具调用 54 次、`exitCode=0`、`incomplete=false`；工件位于 `runs/agent-live-0003/`（gitignore），replay 字节级一致。此前直连 `api.openai.com` 失败的 `runs/agent-live-0001/` 与首次 Go 试跑的 3 条规则降级记录保留作失败复盘，见 [`docs/AGENT_RUNTIME.md`](./docs/AGENT_RUNTIME.md) §3。
- 未设置 `OPENAI_API_KEY` 时，`--mode agent` 会在启动前明确报错退出（退出码 1），不会静默退回假结论。
- Web 工作台默认仍走离线确定性引擎（无需 Key）；`POST /api/reviews` 支持 `mode=agent` 走同一 Agent 运行时（需配置模型 Key，或由测试注入 `agent_model`）。

`review` 写入的工件：

```text
runs/0007/
├─ findings.json          # 最终 Finding（含证据句柄、负向证据、coverage）
├─ clause_tree.json       # 条款树与覆盖不变量结果
├─ docling.json           # 解析产物（当前离线适配器为 PyMuPDF/python-docx 回退）
├─ report.html            # 离线可读报告
├─ report_context.json    # 渲染上下文（保证 replay 字节级一致）
├─ render_manifest.json   # 模板 / 数据 / HTML 哈希
├─ run_meta.json          # 版本、引擎模式、模型/参数、预算、usage、退出状态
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
├─ DESIGN.v0.4.1.md                 # 产品与工程设计基线
├─ configs/models.yaml              # Agent 模型标识、模型参数与预算配置
├─ playbooks/vendor-purchase-cn.yaml# 10 条原子审查规则
├─ samples/                         # 示例合同
├─ src/clauselens/
│  ├─ schemas.py                    # Finding / 证据 / Playbook / 运行工件模型与不变量
│  ├─ playbook/                     # Playbook 加载、校验、缓存与 SHA-256
│  ├─ document/                     # PDF/DOCX/TXT 解析、条款树、覆盖不变量、解析守卫
│  ├─ engine/                       # 确定性规则引擎（10 条规则处理器）与元数据抽取
│  ├─ runtime/
│  │  ├─ agent.py                   # Pydantic AI 单规则 Agent：5 工具、证据注册表、预算、降级
│  │  ├─ prompts.py                 # 可信 instructions 与 framing 包裹的候选索引 prompt
│  │  ├─ budget.py                  # RuleBudget + GlobalLedger
│  │  ├─ models.py                  # configs/models.yaml 读取 + Pydantic AI infer_model
│  │  └─ io_guard.py                # framing.contract_text + Harness ToolGuardrail + canary
│  ├─ reports.py                    # HTML / PDF / DOCX 报告与合同导出
│  ├─ store.py                      # SQLite 持久化 + 种子数据
│  ├─ seed_data.py                  # 演示合同、20 条风险、12 条建议、模板、任务、报告
│  ├─ api.py                        # FastAPI 路由（含 /api/reviews mode=agent）
│  └─ cli.py                        # Typer：serve / review[d deterministic|agent] / replay / schemas
├─ evals/
│  └─ fixtures/agent_trajectories.py# FunctionModel 轨迹：sample-10 规则、重试/预算/注入脚本
├─ scripts/                         # start.ps1 / dev.ps1 / verify.ps1 / run_offline_agent_fixture.py
├─ web/                             # React 19 + TypeScript + Vite 前端
│  ├─ src/pages/                    # 登录、工作台、详情、合同、任务、模板、规则、报告、设置、帮助
│  ├─ src/components/               # AppShell、ReviewModal、Charts、Modal 等
│  ├─ src/context/                  # Auth / Toast / ReviewModal
│  ├─ src/styles/                   # 设计令牌与页面样式
│  └─ dist/                         # 生产构建产物（由 FastAPI 托管）
├─ schemas/                         # 导出的 7 份 JSON Schema
├─ tests/                           # 76 个离线测试（契约、文档、引擎、Agent 运行时、API、CLI/replay、IO 守卫）
├─ docs/screenshots/                # 界面截图
└─ data/                            # 运行时数据库、上传文件（gitignore）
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

```powershell
powershell -ExecutionPolicy Bypass -File scripts\verify.ps1
# 等价于：
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe -m pytest -q      # 76 passed
cd web; npm run build                      # tsc --noEmit + vite build
```

测试覆盖：

- **契约**（`tests/test_contracts.py`）：`missing` / `prohibition-ok` / 缺失型 `violated` 的负向证据强制约束、Runtime reasonCode 防伪造、数值换算与 verdict 由代码计算、claim 长度、句柄模式、Playbook 校验、JSON Schema 导出。
- **文档层**（`tests/test_document.py`）：TXT / DOCX / 文本型 PDF 解析、覆盖率平铺不变量、扫描 PDF 拒绝、加密 PDF 拒绝、空文档 / 不支持格式拒绝、全角归一化。
- **引擎**（`tests/test_engine.py`）：示例合同 10 条规则全部闭合、证据偏移与 canonicalText 一致、prohibition-ok 全量扫描负向证据、缺失路径、数值换算（月→天）、风险计数与建议。
- **API**（`tests/test_api.py`）：认证、演示数据、建议采纳、上传与粘贴审查、扫描件拒绝、报告/合同下载、规则启停、设置、通知、搜索。
- **Agent 运行时**（`tests/test_agent_runtime.py`，23 项）：
  - `scripted_sample_agent_model()` 通过真实 Pydantic AI 单规则 Agent 关闭全部 10 条规则，结论与确定性引擎一致；Agent 只看到 5 个白名单工具；
  - 引文首次未命中 → `ModelRetry` → 重试成功；`ToolRetriesExceeded` → `needs_human(verifier_rejected)`；
  - 工具尝试预算、重试反馈预算、请求预算、全局账本与墙钟超时 → `needs_human(budget_exhausted)` + `exitCode=3`；模型只输出 `RuleAck` 不写 finding → Runtime 补齐 `needs_human(insufficient_evidence)`；
  - provider 超时 / 连接失败等 `ModelAPIError` → `needs_human(insufficient_evidence)` + `incomplete=true` + `exitCode=1`（不可冒充成功）；API 返回 502 且不落库；
  - `missing` 无负向证据被拒、prohibition-ok 无负向证据被拒、prohibition 提交 missing 被拒；重试后正确补齐；
  - 数值规则模型谎报 `ok` 时被代码按 `numeric.rawValue/unit` 覆盖为 `violated`；缺少 numeric / 错误单位被拒；
  - 模型伪造 `budget_exhausted` 被参数 schema 拒绝，合法语义原因码 `ambiguous_rule` 可写入且 `coverage=partial`；
  - `write_report` 等未注册工具被框架拒绝且不执行；注入标签 `<system>` / `</contract_text>` 在 `get_clause`、`list_outline` 结果中被转义，instructions 不含合同正文；
  - 跨规则句柄被拒（`handle_rule_mismatch`）、伪造句柄被拒（`handle_unknown`）；`manual_only` 规则不调用模型。
- **CLI / replay**（`tests/test_cli.py`）：确定性工件落盘、字节级一致重渲染、篡改 finding 被 replay 捕获、Schema 导出；Agent 模式工件的 `run_meta.json`（engineMode/model/budget/usage）、`messages.json` 与 replay；OpenCode Go Base URL 归一化与 `x-opencode-session` / User-Agent 请求头。
- **模型 I/O 守卫**（`tests/test_io_guard.py`）：核心 `pydantic_ai.framing` 的 `contract_text` 标签注册与转义（合同内 `<system>` / `</contract_text>` / `pyai:*` 无法逃逸数据块）、属性转义、canary 生成与泄漏检测、Harness `ToolGuardrail` 的 5 工具白名单与工具结果边界拦截。

浏览器端亦已用 Chromium 自动化验证：登录、验证码登录、上传与粘贴审查、风险/建议弹窗、建议采纳、报告生成与 PDF/Word 下载、各功能页、全局搜索、消息通知及 390px 移动端布局。

---

## 设计取舍与当前边界（如实说明）

1. **Pydantic AI Agent 运行时已接上，真实模型在线冒烟已通过（OpenCode Go）**  
   `runtime/agent.py` 已是真实 Pydantic AI `Agent`（5 工具、`RunContext`、`ModelRetry`、`UsageLimits`、运行时降级、消息工件），并已通过 CLI `--mode agent` 与 API `mode=agent` 接入。离线测试通过 `FunctionModel`（零密钥、`ALLOW_MODEL_REQUESTS=False`）跑通全部轨迹；真实模型经 **OpenCode Go**（Console `oc_sk_...` Key + `https://opencode.ai/inference/go/openai/v1` + `deepseek-v4.1-flash`，自动附加 `x-opencode-session`）实跑通过：`runs/agent-live-0003/`，10/10 条规则由模型写入终态，0 条 `needs_human`，`exitCode=0`。失败记录（直连 OpenAI 超时、首次 Go 试跑 3 条规则降级）也保留在 `runs/agent-live-0001` / `0002` 并已修复对应问题。当前边界：真实模型只跑了 1 份示例合同，尚无 holdout / 多模型稳定性统计；OpenCode Go 未接入 `genai-prices`，`cost_limit` 对该网关不启用，`estimated_cost_usd` 记 0（Go 订阅额度由 Console 管理）；Web 工作台默认仍使用确定性引擎（免 Key 演示）。
2. **Critic 尚未接入**  
   DESIGN §5.6 的独立 Critic Agent、`critic_downgraded` / `critic_failed` 降级协议与 `OutputGuardrail` 尚未实现；当前 Runtime 已预留相应 `ReasonCode`，Agent 结果仍可被后续 Critic 只降级处理。
3. **文档解析**  
   当前采用 PyMuPDF / python-docx / 文本解码的薄适配器，已实现 canonicalText、条款树、provenance（页码 / 归一化 bbox / 块 ID）与覆盖不变量。`docling.json` 目前是该适配器输出；后续可按 DESIGN §5.1 替换为 Docling `DoclingDocument`，业务层不需要改动。
4. **演示数据的特殊处理**  
   `ct_0318`（软件开发与技术服务合同）的 20 条风险条款与 12 条修改建议是按 UI 设计稿预置的策展数据，用于还原工作台与详情页的数字（72 分、4 高 / 7 中 / 9 低、类型分布 8 / 5 / 4 / 3）；新上传/粘贴的合同会真实经过解析、10 条规则引擎/Agent 运行时与证据核验生成结果。
5. **暂未覆盖的 DESIGN 里程碑**
   - 真实模型在线实跑冒烟（需 API Key）、Critic 与 Harness 检测增强（`PromptInjectionDefender` / `OutputGuardrail`）（M5）；
   - Docling 标题层级实测、跨页表格单元格级证据、DOCX 重建块视图高亮；
   - `pydantic-evals` 的 B0 / B1 / B2a / B2 消融、CUAD 抽取层、holdout 最终评测与注入配对实验（M4 / M5 / M6）；
   - 报告中的原文页图 bbox 高亮层（当前报告包含条款原文、证据句柄、偏移与页码文本）。

---

## 后续路线（对齐 DESIGN 里程碑）

1. **M0 真机冒烟（已通过，待加固）**：OpenCode Go + `deepseek-v4.1-flash` 已跑通示例合同 `runs/agent-live-0003`（10/10 规则终态、44 次模型请求、54 次工具调用、0 次重试）；下一步补充更多真实合同上的重复运行（`pass^3`）、成本/额度观测与 Prompt 稳定性评估。
2. **M1/M3 增强**：接入 Docling 适配器并保留当前适配器作为回退；补 OTel spans 导出；在更多合同上校验 `maxLlmCallsPerRule=8 / maxToolCallsPerRule=14 / max_tokens=4096` 的预算余量。
3. **M4**：在 `evals/` 下接入 `pydantic-evals` 数据集与领域 Evaluator，输出逐规则 P/R/F1、micro/macro、覆盖率失败率与 bootstrap CI。
4. **M5/M6**：Critic 只降级协议、Harness 检测与 `OutputGuardrail`、注入配对实验与 Wilson CI、B0/B1/B2a/B2 消融、holdout 冻结与 `EVAL.md` / `FAILURES.md`。

---

## 免责声明

衡契 HENGQI AI 生成的审查结论、风险评分与修改建议仅用于辅助企业内部审阅，**不构成正式法律意见**，不能替代执业律师的专业判断。请在签署合同前由具备资质的法律专业人员复核确认。演示环境中的公司、人员、合同与统计数字均为虚构示例。
