# ClauseLens 评测（M4：Pydantic Evals + 领域 Evaluator）

对应 `DESIGN.v0.4.1.md` §7.0 / §7.2 / §7.5 的第一版落地：**用 `pydantic-evals` 驱动评测，不自研评测运行器**。dev 集为 **3 份合成合同**（30 个 `(合同, 规则)` 评分项），**没有真实合同或人工独立标注**；CUAD span 抽取评测层已落地（`evaluation/cuad.py` loader+span P/R/F1），但数据集不随仓库分发，需本地下载后设 `CLAUSELENS_CUAD_PATH`（CC BY 4.0，英文合同，分数不代表中文审查准确率）；silver holdout v1 已冻结于 `evals/holdout-v1/`（4 份公开示范文本 / 40 项），本人标注未完成、正式评测未运行；下面的数字只用于验证评测管线与开发回归，不能表述为真实合同泛化能力或法律准确性。

## 目录与数据

```text
evals/
├─ cases/dev/*.yaml           # 评测输入：case_id / split / source_type / contract_path / metadata
├─ gold/dev/*.yaml            # 独立 gold：逐规则 verdict + 可选 exclusions（不进分母，必须写原因）
├─ fixtures/agent_trajectories.py   # 既有 FunctionModel 离线轨迹（用于 agent-fixture 后端）
└─ results/                   # `clauselens eval` 输出（metrics.json / report.json / report.txt / dataset.json / manifest.json）
```

- `cases/` 与 `gold/` 按 `case_id` 一一对应；`clauselens eval` 会校验：split 一致、无重复、合同文件存在、gold 标签覆盖 Playbook 中除 `exclusions` 外的全部规则。
- 当前 dev 用例：`synthetic-saas-subscription`（13 叶子条款）、`synthetic-software-development`（15）、`synthetic-vendor-purchase`（8）。`sourceType` 全部为 `synthetic`；报告的 `bySourceType` 会分开统计，当前 `real` 分组为空。
- **Gold 标注约定（合成开发集 + 外部模板通用口径）**：
  - `violated`：合同存在针对该事项的相关条款但内容违反规则，或缺少规则要求的必备要素（例如约定了逾期违约金但金额/比例留空、有保密义务但未约定期限、争议解决选项为未填写/未勾选空白）；
  - `missing`：合同没有可支持该规则的约定——完全没有针对该事项的约定（仅无关提及、定义或纯勾选模板选项不算相关约定）；数值型规则没有可换算的约定值也记 `missing`；
  - `ok`：满足规则（禁止性规则为未发现反例，必须带负向证据）；
  - 模板中 `□` 选项未勾选（或无 `√/☑` 标记）不视为已约定；`□` 选项行的存在本身不构成“同时约定仲裁与诉讼”；
  - 无法裁决的条目写入 `exclusions: [{rule_id, reason}]`，对应 `(合同, 规则)` 不进任何分母，但 `excludedItems` 会在 `metrics.json` 中报告。当前 dev 集无排除项。
  - 这些标签由项目按 Playbook 定义编写，**不是独立法律标注，也不是 holdout**。

## 运行

```powershell
$env:PYTHONPATH = "src;."

# 1) 离线确定性引擎（零 Key，推荐先跑；--repeat 3 计算 pass^3）
.venv\Scripts\python.exe -m clauselens eval --backend deterministic --repeat 3 --out evals\results\dev-deterministic-001 --no-progress

# 2) FunctionModel 驱动的真实 Pydantic AI Agent 运行时（仅 synthetic-software-development）
.venv\Scripts\python.exe -m clauselens eval --backend agent-fixture --case synthetic-software-development --out evals\results\dev-agent-fixture-001 --no-progress

# 3) 真实模型 + Pydantic AI Agent（读取 .env / configs/models.yaml；实时模型，无 fixture 回退）
.venv\Scripts\python.exe -m clauselens eval --backend agent --repeat 1 --out evals\results\dev-agent-001 --no-progress
```

可选：`--bootstrap-resamples 2000`（默认）、`--bootstrap-seed 20250601`、`--max-concurrency 2`、`--case <id>`（可重复）、`--evals-dir evals`。

> 实时后端 `--backend agent` 会真实调用模型（3 份合同约 130 次请求、约 3–6 分钟），不属于默认离线测试；离线测试套件只跑 deterministic 与 agent-fixture。实时运行记录见 `evals/results/` 与 `evals/README.md` 末尾。

## 接入方式（薄封装）

- `evals/cases` + `evals/gold` → `Case(name=case_id, inputs=EvalInputs, expected_output=GoldLabels, metadata={...})` → `Dataset(name, cases, evaluators=[VerdictEvaluator, EvidenceInvariantEvaluator], report_evaluators=[ContractMetricsReportEvaluator])`。
- `Dataset.evaluate(task, repeat=..., max_concurrency=..., metadata={"repeat": ...})`：任务直接调用 `review_contract`（deterministic）或 `run_agent_review`（agent / agent-fixture），不经过 CLI 子进程。
- 独立实现的 `EvalOutput` 只保存证据/不变量审计所需的字段；`evaluation/models.py::build_eval_output` 会**重新核验**每条证据的 handle 格式、canonical span 与 clause 范围、负向证据候选覆盖，避免只信任 Runtime 自报计数。
- 输出文件：
  - `metrics.json`：结构化指标（schemaVersion=1.0.0、run 元数据、counts、micro、macro、perRule、bySourceType、passK、failureReasons、usage、ci）；`run` 中记录 codeVersion / gitCommit / playbookSha256 / datasetSha256 / promptSha256 / sourceHashes。
  - `report.json`：Pydantic Evals `EvaluationReport` 完整序列化（cases 的 scores/assertions/metrics、report analyses、failures、report_evaluator_failures）。
  - `report.txt`：Pydantic Evals `report.render()` 的可读表格。
  - `dataset.json`：本次实际使用的输入 / gold / metadata / evaluator 名称快照；`manifest.json`：运行清单与文件哈希。

## 指标口径（`clauselens/evaluation/metrics.py`）

计分单位为 `(合同, 规则)`；gold ∈ `{ok, violated, missing}`。预测为 `needs_human`、finding 缺失或无效都算**弃权**，永不算正确正例，也不计为负例误报。

- **风险正例**：`violated` 或 `missing`；**检出 TP** = gold 正例且预测为 `violated/missing`（先看是否检出风险，不要求类型一致）。
- `detectionPrecision = TP / (TP + FP)`；`detectionRecall = TP / (TP + FN)`（FN 包含弃权与漏检）；`detectionF1 = 2PR/(P+R)`，当 P/R 均有定义且和为 0 时 F1=0；P/R 分母为 0 时记 `null/n/a`。
- `verdictAccuracy` = 预测与 gold 三分类完全一致的比例；`typeConsistencyRate` = gold 正例中预测类型与 gold 完全一致的比例（测 `violated` vs `missing` 类型一致性）。
- `highRiskRecall` = 仅 `risk=high` 的 gold 正例检出率；`negativeFalsePositiveRate` = gold 为 `ok` 中预测为正例的比例（**负例误报率**）；`abstentionRate` = 全部评分项中弃权比例。
- `coverageFailureRate` = `coverage.status != sufficient`（`partial` / `unknown` / finding 缺失）的比例；`negativeCoverageFailureRate` = 需要负向证据（`missing`、缺失型 `violated`、prohibition-ok）中负向证据不完整的比例。
- `invariantPassRate` = 逐条证据/负向证据/规则校验通过的比例（`invariantOkItems / items`）；`EvidenceInvariantEvaluator` 另行断言每条合同运行的 findings 数=规则数、无重复/缺失、schema 合法、0 未核验引文、负向覆盖完整、无 `runtime_error`。
- **per-rule P/R/F1**：对每条规则在全部合同上的评分项计算相同二分类指标；`goldPositives=0` 时 recall/F1 记 `null`，`predictedPositives=0` 时 precision/F1 记 `null`。
- **micro**：把全部 `(合同,规则)` 汇集后计算（每个评分项等权）；**macro**：对有定义的逐规则指标取算术平均（`macro.*.rules` 报告参与平均的规则数；均为 null 的规则不参与）。
- **Synthetic vs real**：`bySourceType` 分别输出 counts / micro / macro / contracts；当前只有 `synthetic`，`real` 分组在 `metrics.json` 中不出现（README/报告会如实说明）。
- **pass^k**：`repeat >= 2` 时：
  - 合同级：`contractInvariantsAllRunsRate`（该合同所有重复运行均满足不变量）、`contractExactAllRunsRate`（所有重复运行均完全正确，即每条规则与 gold 一致且不变量通过）；
  - finding 级：`findingStabilityRate`（同一 `(合同,规则)` 跨所有重复预测相同）、`findingExactAllRunsRate`（跨所有重复都与 gold 一致）；
  - `repeat >= 3` 时另写 `pass3ContractInvariantsRate` / `pass3ContractExactRate` / `pass3FindingStabilityRate` / `pass3FindingExactRate`。
- **失败原因分布** `failureReasons`：`budget_exhausted` / `insufficient_evidence` / `ambiguous_rule` / `conflicting_clauses` / `verifier_rejected` / `critic_*` / `parse_incomplete` / `schema_invalid` / `missing_finding` / `unverified_evidence` / `runtime_error` 的计数。
- **95% CI**：
  - Wilson 区间：优先 `statsmodels.stats.proportion.proportion_confint(method="wilson")`（`wilson95`），缺失时使用等价纯 Python 公式回退；
  - 合同级 cluster bootstrap：以**合同**为重采样单位（不是 finding），优先 `scipy.stats.bootstrap` 百分位法（2000 次，默认 seed 20250601），缺失时使用等价纯 Python 百分位回退（`clusterBootstrap95`）；同时报告 `contracts`、`items`、`goldPositives`。当前只有 3 份合同，CI 仅供管线自检，不具统计效力。

## 当前边界与后续（M4 之后）

- 本数据集为 **3 份合成合同、单 split=dev、无真实合同/holdout（CUAD 层见上）**；`evals/README.md` 与结果中的数字不得当作业务泛化结论。
- `pydantic-evals` 已负责 Dataset/Case/Evaluator/ReportEvaluator/repeat/report 渲染；**注入配对实验 / ASR 与 Wilson CI**（`clauselens injection-eval`，结果 `evals/results/injection-*`，含真实模型子集）与 **B0/B1/B2a/B2 真实消融**（`clauselens ablation`，结果 `evals/results/ablation-dev-001`）是独立于本 dev 评测集的 M5 评测入口，说明与边界见 [`docs/SECURITY_EVAL.md`](../docs/SECURITY_EVAL.md)、[`docs/INJECTION_LIVE.md`](../docs/INJECTION_LIVE.md) 与 [`docs/ABLATION.md`](../docs/ABLATION.md)。
- 人工独立复核、blind gold、合同级 bbox/单元格证据评测与真实 holdout 属于后续 M4/M6；当前 `deterministic` 可作为开发基线；`agent-fixture` 只覆盖 software 合同；`agent` 是真实模型评测入口。
- 当前已知开发基线会暴露的问题：确定性引擎在 `synthetic-vendor-purchase` 的 `ip-ownership` 上把 6.1（保留背景软件许可）+ 6.2（定制模块归甲方）误判为 `violated`（gold=`ok`），因此 dev 集确定性 micro P=13/14、Verdict 完全一致 29/30；这是评测管线发现真实回归的示例，不修改规则/引擎结果来刷分。

## 当前已生成结果（dev 集）

所有结果目录都保存 `metrics.json` / `report.json` / `report.txt` / `dataset.json` / `manifest.json`，`manifest.json` 记录生成时的 `gitCommit`、Playbook SHA-256、数据集 SHA-256、Prompt 文件哈希与每个输入/gold/合同文件的 SHA-256。默认 bootstrap 重采样 2000 次、seed=20250601。

| 结果目录 | backend | repeat | 合同 / 评分项 | Micro P / R / F1 | Verdict 一致 | 正例类型一致 | 相关证据不变量 | pass^k | 备注 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `evals/results/dev-deterministic-001` | deterministic | 3 | 3 / 90 | 92.9% / 100% / 96.3%（P 13/14，F1 Wilson 下限 0.909，bootstrap F1 [0.909, 1.0]） | 96.7%（29/30，3 次重复均同） | 100% | 覆盖率失败 0%；负向覆盖失败 0%；未核验引文 0；逐条不变量通过 100% | 合同级不变量 1.0；合同级完全正确 2/3（vendor 的 `ip-ownership` FP 拉低）；finding 稳定 1.0；finding 完全正确 96.7% | 确定性引擎离线基线；`vendor-purchase/ip-ownership` 暴露 1 个 FP；高风险 Recall 100%，负例误报 5.9%（1/17），弃权 0% |
| `evals/results/dev-agent-fixture-001` | agent-fixture | 1 | 1 / 10 | 100% / 100% / 100% | 100% | 100% | 覆盖率失败 0%；负向覆盖失败 0%；逐条不变量通过 100% | repeat<3 未计算 | 真实 Pydantic AI Agent 运行时 + `FunctionModel` 脚本；模型请求 28 次、工具 18 次、输入 3,917 / 输出 534 tokens；单合同 n=1，无 bootstrap CI |
| `evals/results/dev-agent-001` | agent | 1 | 3 / 30 | 100% / 100% / 100%（P/R Wilson 下限 0.772；F1 bootstrap [1.0, 1.0]） | 96.7%（29/30） | 92.3%（12/13） | 覆盖率失败 0%；负向覆盖失败 0%（8 个需要负向证据的评分项全通过）；未核验引文 0；逐条不变量通过 100% | repeat<3 未计算 | 真实 OpenCode Go `deepseek-v4.1-flash`（无 fixture 回退）；132 次模型请求、150 次工具调用、输入 550,952 / 输出 29,146 tokens、总墙钟 244.2 秒（3 合同并发 2）；唯一错误：`synthetic-vendor-purchase/confidentiality-term` 模型判 `missing`、gold 为 `violated`（检测仍为 TP，类型不一致）；负例误报 0%、弃权 0%、高风险 Recall 100% |

> 离线结果只验证评测管线、证据不变量与回归定位；`dev` 只有 3 份合成合同，不是 holdout，不构成泛化能力证据。`dev-agent-001` 是本轮 M4 的真实模型 dev 评测，`gitCommit=19cf876`；其结果与更早的单次实跑工件 `runs/agent-live-0003/0004/0005` 相互独立（均为合成合同），模型对 `confidentiality-term` 的 `violated/missing` 类型判断在两次运行间也有波动，说明类型一致率指标需要后续重复实验（`--repeat 3`）观察稳定性。
