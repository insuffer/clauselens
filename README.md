# 衡契 HENGQI AI · ClauseLens（条款透镜）

> **让每一份合同，经得起推敲。**  
> 一个能读懂合同、对照审查清单逐条检查、每条结论都带可回链原文证据的合同审阅工作台。

本项目同时落地了两份输入：

- **产品界面**：`衡契 HENGQI AI` 深色合同审查工作台（登录、工作台、合同详情、合同审查、审查任务、模板库、风险规则库、报告中心、设置与帮助中心），按设计稿还原并可直接交互。
- **审阅内核**：`ClauseLens v0.4.1` 的证据契约、10 条原子审查规则、证据句柄、确定性查询族与负向证据、覆盖不变量、可回放工件与离线报告导出。

> 设计基线见 [`DESIGN.v0.4.1.md`](./DESIGN.v0.4.1.md)。本仓库当前是 **第一阶段可运行版本（M0–M3 的离线闭环 + 完整工作台）**：默认不调用远程模型、无需 API Key，开箱即可完成“上传/粘贴合同 → 逐条审查 → 查看证据 → 采纳建议 → 导出 PDF/Word/HTML 报告”的全流程。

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

### 3. 默认审查清单（`playbooks/vendor-purchase-cn.yaml`）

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

# 离线审查一份合同并写入可回放工件
clauselens review samples/software-development-service.txt --out runs/0007/

# 不调用模型，只校验工件并重渲染报告
clauselens replay runs/0007/ --out runs/0007/report/

# 导出 Finding / 证据 / Playbook / 运行工件 JSON Schema
clauselens schemas --out schemas/
```

未安装为可执行脚本时，用 `.venv\Scripts\python.exe -m clauselens <command>` 等价调用。

`review` 写入的工件：

```text
runs/0007/
├─ findings.json          # 最终 Finding（含证据句柄、负向证据、coverage）
├─ clause_tree.json       # 条款树与覆盖不变量结果
├─ docling.json           # 解析产物（当前离线适配器为 PyMuPDF/python-docx 回退）
├─ report.html            # 离线可读报告
├─ report_context.json    # 渲染上下文（保证 replay 字节级一致）
├─ render_manifest.json   # 模板 / 数据 / HTML 哈希
└─ run_meta.json          # 版本、Playbook 哈希、预算/耗时/退出状态
```

`replay` 输出 `replay_manifest.json`：校验 schema、规则覆盖数量、证据句柄、canonical 偏移与引文一致性，并比较重渲染 HTML 的 SHA-256；任何篡改或缺失都会以退出码 `1` 结束并记录结构化差异。

---

## 项目结构

```text
合同审查/
├─ DESIGN.v0.4.1.md                 # 产品与工程设计基线
├─ playbooks/vendor-purchase-cn.yaml# 10 条原子审查规则
├─ samples/                         # 示例合同
├─ src/clauselens/
│  ├─ schemas.py                    # Finding / 证据 / Playbook / 运行工件模型与不变量
│  ├─ playbook/                     # Playbook 加载、校验、缓存与 SHA-256
│  ├─ document/                     # PDF/DOCX/TXT 解析、条款树、覆盖不变量、解析守卫
│  ├─ engine/                       # 确定性规则引擎（10 条规则处理器）与元数据抽取
│  ├─ runtime/                      # io_guard.py：framing.wrap 标签 + Harness ToolGuardrail
│  ├─ reports.py                    # HTML / PDF / DOCX 报告与合同导出
│  ├─ store.py                      # SQLite 持久化 + 种子数据
│  ├─ seed_data.py                  # 演示合同、20 条风险、12 条建议、模板、任务、报告
│  ├─ api.py                        # FastAPI 路由（auth/dashboard/contracts/reviews/...）
│  └─ cli.py                        # Typer：serve / review / replay / schemas
├─ web/                             # React 19 + TypeScript + Vite 前端
│  ├─ src/pages/                    # 登录、工作台、详情、合同、任务、模板、规则、报告、设置、帮助
│  ├─ src/components/               # AppShell、ReviewModal、Charts、Modal 等
│  ├─ src/context/                  # Auth / Toast / ReviewModal
│  ├─ src/styles/                   # 设计令牌与页面样式
│  └─ dist/                         # 生产构建产物（由 FastAPI 托管）
├─ schemas/                         # 导出的 7 份 JSON Schema
├─ tests/                           # 45 个离线测试（契约、文档、引擎、IO 守卫、API、CLI/replay）
├─ docs/screenshots/                # 界面截图
├─ scripts/                         # start.ps1 / dev.ps1 / verify.ps1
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
| POST | `/api/reviews` | 上传文件或粘贴文本，执行审查并生成合同、任务、报告与通知 |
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
.venv\Scripts\python.exe -m pytest -q      # 45 passed
cd web; npm run build                      # tsc --noEmit + vite build
```

测试覆盖：

- **契约**（`tests/test_contracts.py`）：`missing` / `prohibition-ok` / 缺失型 `violated` 的负向证据强制约束、Runtime reasonCode 防伪造、数值换算与 verdict 由代码计算、claim 长度、句柄模式、Playbook 校验、JSON Schema 导出。
- **文档层**（`tests/test_document.py`）：TXT / DOCX / 文本型 PDF 解析、覆盖率平铺不变量、扫描 PDF 拒绝、加密 PDF 拒绝、空文档 / 不支持格式拒绝、全角归一化。
- **引擎**（`tests/test_engine.py`）：示例合同 10 条规则全部闭合、证据偏移与 canonicalText 一致、prohibition-ok 全量扫描负向证据、缺失路径、数值换算（月→天）、风险计数与建议。
- **API**（`tests/test_api.py`）：认证、演示数据、建议采纳、上传与粘贴审查、扫描件拒绝、报告/合同下载、规则启停、设置、通知、搜索。
- **CLI / replay**（`tests/test_cli.py`）：工件落盘、字节级一致重渲染、篡改 finding 被 replay 捕获、Schema 导出。
- **模型 I/O 守卫**（`tests/test_io_guard.py`）：核心 `pydantic_ai.framing` 的 `contract_text` 标签注册与转义（合同内 `<system>` / `</contract_text>` / `pyai:*` 无法逃逸数据块）、属性转义、canary 生成与泄漏检测、Harness `ToolGuardrail` 的 5 工具白名单与工具结果边界拦截。

浏览器端亦已用 Chromium 自动化验证：登录、验证码登录、上传与粘贴审查、风险/建议弹窗、建议采纳、报告生成与 PDF/Word 下载、各功能页、全局搜索、消息通知及 390px 移动端布局。

---

## 设计取舍与当前边界（如实说明）

1. **离线确定性引擎 vs 真实 LLM 运行时**  
   当前 Web 工作台与 `review` 命令使用 `engine/reviewer.py` 的**确定性规则引擎**完成全部 10 条规则，因此无需任何 API Key 即可离线复现，也便于测试证据契约。`runtime/io_guard.py` 已落地 M0 的模型 I/O 控制原语（`framing.wrap` 的 `contract_text` 标签、canary、Harness `ToolGuardrail`）并通过离线测试；`pydantic-ai-slim`、`pydantic-evals`、`pydantic-ai-harness` 已列入依赖。下一阶段将按 DESIGN §5.3 把真实模型接入为 `Agent` + 5 个 `@agent.tool` + `ModelRetry` + `UsageLimits`，并用 `TestModel`/`FunctionModel` 做零网络回归。
2. **文档解析**  
   当前采用 PyMuPDF / python-docx / 文本解码的薄适配器，已实现 canonicalText、条款树、provenance（页码 / 归一化 bbox / 块 ID）与覆盖不变量。`docling.json` 目前是该适配器输出；后续可按 DESIGN §5.1 替换为 Docling `DoclingDocument`，业务层不需要改动。
3. **演示数据的特殊处理**  
   `ct_0318`（软件开发与技术服务合同）的 20 条风险条款与 12 条修改建议是按 UI 设计稿预置的策展数据，用于还原工作台与详情页的数字（72 分、4 高 / 7 中 / 9 低、类型分布 8 / 5 / 4 / 3）；新上传/粘贴的合同会真实经过解析、10 条规则引擎与证据核验生成结果。
4. **暂未覆盖的 DESIGN 里程碑**
   - 真实 LLM Agent 运行时（M3 在线路径）、Critic 与 Harness 检测增强（M5）；
   - Docling 标题层级实测、跨页表格单元格级证据、DOCX 重建块视图高亮；
   - `pydantic-evals` 的 B0 / B1 / B2a / B2 消融、CUAD 抽取层、holdout 最终评测与注入配对实验（M4 / M5 / M6）；
   - 报告中的原文页图 bbox 高亮层（当前报告包含条款原文、证据句柄、偏移与页码文本）。

---

## 后续路线（对齐 DESIGN 里程碑）

1. **M0 收尾**：将真实模型调用封装进 `runtime/agent.py`，用 `FunctionModel` 固化“引文被拒 → 重试成功 / 耗尽”轨迹，跑通 `ALLOW_MODEL_REQUESTS=False` 的离线回归。
2. **M1/M3**：接入 Docling 适配器并保留当前适配器作为回退；加入 `messages.json` 与 OTel spans；让预算、`maxToolAttemptsTotal`、`maxRetryFeedbackTotal` 进入 `run_meta.json`。
3. **M4**：在 `evals/` 下接入 `pydantic-evals` 数据集与领域 Evaluator，输出逐规则 P/R/F1、micro/macro、覆盖率失败率与 bootstrap CI。
4. **M5/M6**：Critic 只降级协议、注入配对实验与 Wilson CI、B0/B1/B2a/B2 消融、holdout 冻结与 `EVAL.md` / `FAILURES.md`。

---

## 免责声明

衡契 HENGQI AI 生成的审查结论、风险评分与修改建议仅用于辅助企业内部审阅，**不构成正式法律意见**，不能替代执业律师的专业判断。请在签署合同前由具备资质的法律专业人员复核确认。演示环境中的公司、人员、合同与统计数字均为虚构示例。
