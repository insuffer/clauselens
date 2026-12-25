# ClauseLens · 合同审查 Agent

[![CI](https://github.com/insuffer/clauselens/actions/workflows/ci.yml/badge.svg)](https://github.com/insuffer/clauselens/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)


带证据契约的合同审阅工作台：逐条对照审查清单检查合同，每条结论都必须绑定可回链的原文证据，证据不足时 fail-closed 转人工复核。

**在线演示：https://lyocearn.top/clauselens/**（演示模式，公开文本与合成样本；演示账号登录，验证码自动填充）

## 界面预览

| 登录页 | 审查工作台 |
| --- | --- |
| ![登录页](docs/screenshots/login.png) | ![审查工作台](docs/screenshots/dashboard.png) |

![合同审查详情](docs/screenshots/detail.png)

## 快速开始

### Docker（推荐）

```bash
docker compose up --build
# 打开 http://127.0.0.1:8000
```

演示认证默认开启（种子演示账号 + 固定演示码）；非演示部署请设置 `CLAUSELENS_DEMO_AUTH=0`。

### 本地运行

环境：Python ≥ 3.11、Node.js 20+。

```bash
python -m venv .venv
.venv/bin/pip install -e .          # Windows: .venv\Scripts\pip install -e .
cd web && npm install && npm run build && cd ..
.venv/bin/clauselens serve --host 127.0.0.1 --port 8000
```

默认使用离线确定性引擎，零密钥可复现；配置模型后可在审查弹窗切换 AI Agent 运行时。

## 架构概览

```
web/ (React + Vite) ──HTTP──> FastAPI (src/clauselens/api.py)
                                ├─ engine/     离线确定性审查引擎
                                ├─ runtime/    Pydantic AI Agent 运行时（工具治理、预算、轨迹）
                                ├─ document/   合同解析（PyMuPDF / python-docx / Docling 适配器）
                                ├─ evaluation/ 评测管线（pydantic-evals）
                                └─ MCP 外部工具接入（官方 MCP SDK）
```

- **后端**：FastAPI + SQLite，审查结论、证据句柄与运行轨迹持久化存储。
- **前端**：React 工作台（登录、合同详情、审查任务、模板库、风险规则库、报告中心）。
- **可观测**：OpenTelemetry 追踪；Agent 运行轨迹落盘可回放。

## 核心能力

- **证据契约**：审查结论强制携带条款原文与定位句柄，数值类证据做精确匹配校验，杜绝子串误判与无证据结论；模型输出经结构化校验后才可落库。
- **MCP 工具接入**：通过 MCP 协议接入外部工具，调用经权限治理与参数校验；外部工具不可用时降级为人工处理，不阻塞主流程。Agent 运行时仅挂载 5 个只读/记录工具，带预算上限与纠错重试。
- **权限与安全治理**：多轮安全审查覆盖静态资源路径穿越、PII 分片脱敏绕过、报告确认冻结、设置毒化等；可选提示注入防御（Tier-1 模式匹配 / Tier-2 本地 ONNX 语义分类器，默认仅报告）。
- **评测闭环**：`clauselens eval` 驱动评测管线，逐规则 P/R/F1、覆盖不变量、失败原因分布与置信区间；CI 含后端、Tier-2 ONNX、前端、Docker 四个 job，219 项测试通过。

## 诚实边界

- 数据为**公开示范文本 + 合成样本**，没有真实合同、没有真实用户。
- 标注为单人标注 + 模型第二标注的 **silver set**；本人 pass1 标注尚未完成（为空），正式评测未运行，没有独立人工 gold。现有指标只用于管线自检与开发回归，不代表法律准确性。
- 演示环境未配置真实模型密钥，默认离线确定性引擎。

详细开发记录、评测与消融细节见 [docs/README-full.md](docs/README-full.md)；设计基线见 [docs/设计规划书.md](docs/设计规划书.md)，失败案例复盘见 [docs/FAILURES.md](docs/FAILURES.md)。

## 目录结构

```
├── src/clauselens/   后端与审查内核（api / engine / runtime / document / evaluation）
├── web/              React 前端
├── configs/          审查规则与运行配置
├── playbooks/        审查清单（playbook）
├── schemas/          数据契约 schema
├── samples/          公开示范文本与合成样本
├── evals/            评测集与评测说明
├── tests/            后端测试
├── scripts/          辅助脚本
└── docs/             设计文档、评测报告与完整开发记录
```

## License

[MIT](LICENSE)
