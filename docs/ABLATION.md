# B0 / B1 / B2a / B2 真实模型消融（DEV，3 次重复）

对应 `DESIGN.v0.4.1.md` §7.4（基线与消融矩阵）与 §5.6（Critic 去留）。  
代码：[`src/clauselens/runtime/baselines.py`](../src/clauselens/runtime/baselines.py)（B0/B1）、[`src/clauselens/evaluation/ablation.py`](../src/clauselens/evaluation/ablation.py)（四行对照与表）。  
结果：[`evals/results/ablation-dev-001/`](../evals/results/ablation-dev-001/)（`ablation.json` / `ablation.txt` / `manifest.json` / `systems/{b0,b1,b2a,b2}/`）。

> **重跑与来源说明**：修复 `record_finding` 重复 supporting handle 缺陷（`750bd6d`）后，B2a / B2 在 `a717773` 重跑；`ablation.json.run` 记录 `executedSystems=["B2a","B2"]`、`reusedSystems=["B0","B1"]`、`systemSources` 与 `gitCommit=a717773`。B0 / B1 复用此前运行结果（两者代码路径不受本次修复影响，模型/数据/预算一致）。下文所有数字均为**重跑后的最终结果**；修复前首轮暴露的 3 个 `duplicate_handle` 已在 `FAILURES.md` §7 记录为已修复。

## 1. 设置（公平性约束）

- **数据**：dev split 的 3 份合成合同（`synthetic-software-development`、`synthetic-vendor-purchase`、`synthetic-saas-subscription`），10 条规则 = 30 个 `(合同, 规则)` 评分项/次；**`repeat=3`** → 每系统 9 次合同运行 / 90 个评分项。仍是合成 dev 小样本，**不是 holdout、不是真实合同、不是泛化结论**。
- **模型**：四系统同一模型 `openai-chat:deepseek-v4.1-flash` @ OpenCode Go；`temperature=0`；同一 Playbook（sha256 `635ff41c…`）；同一预算策略（`configs/models.yaml`：单规则 8 请求 / 14 工具调用 / 24 尝试、全局 80 请求、单规则墙钟 90s）。`temperature=0` 下主 Agent 仍出现 run 间波动（见 B2a vs B2 的误判项）。
- **模型设置例外（如实说明）**：B1/B2a/B2 使用 `max_tokens=4096`；**B0 需要把 10 条规则的 judgments 放进一次结构化输出**，首次 4096 时有 1/9 次运行报 `OutputTokenLimitExceeded`，之后给 B0 设置 `max_tokens=max(配置值, 8192)` 并重跑 B0（重跑 9/9 成功）。该例外只扩大 B0 单次输出上限，不改变模型/temperature/请求预算；记录在 `FAILURES.md`。
- **系统定义**：
  - **B0**：单次长上下文 Prompt（无工具；整份合同经 `framing.wrap` + Playbook 规则 → `B0Output` 一次输出全部规则 judgment；可附原始引文字符串）。B0 没有引文句柄、覆盖摘要与负向证据协议；引文事后用同一核验器检查。
  - **B1**：逐规则 Pydantic AI Agent，同一套 5 个工具与预算；`record_finding` 直接接收 `supporting_quotes` 原始引文，**不做句柄/引文核验、不强制负向证据覆盖**（`quote_clause` 可用但可选）；不提供覆盖摘要（`coverage_status=unknown`）；引文事后核验。
  - **B2a**：当前完整证据协议（`quote_clause` 句柄、引文核验、缺失/禁止性 `negativeEvidence` 覆盖、`ModelRetry`），Critic 关闭（默认）。
  - **B2**：B2a + Critic（无工具第二 Agent，只允许 `uphold` / `downgrade` 为 `needs_human(critic_downgraded)`，`OutputGuardrail` 拦 canary/空 rationale，失败只把送审 finding 降为 `critic_failed`）。
- **评分**：四系统输出都映射为统一 `EvalOutput`，用 M4 的 `VerdictEvaluator` / `EvidenceInvariantEvaluator` / `ContractMetricsReportEvaluator` 计算；同一 verifier 核验引文。Wilson 95% CI 用 statsmodels，cluster bootstrap 以合同为重采样单位（n=3，CI 很粗）；失败/未提交记弃权或无效，不算正确。`B0/B1` 没有负向证据协议，因此其 `negativeCoverageFailureRate` / `invariantPassRate` 天然偏低，这是"协议缺失"的度量而不是将其直接隐藏。

## 2. 四行质量 + 成本对照表（`evals/results/ablation-dev-001/ablation.txt`）

模型请求/工具/Token 为 9 次运行合计（平均/次见括号）；墙钟为系统级并发（`--max-concurrency 3`）下的运行耗时，受供应商延迟波动影响，仅作参考；Go 未接入 `genai-prices`，`estimatedCostUsd=0`，**成本以请求数、工具调用与 token 衡量**。

| 系统 | Verdict 完全一致 | 检出 P | 检出 R | 检出 F1 | 高风险 Recall | 正例类型一致 | 弃权率 | 可核验引文率 | 逐条不变量通过 | pass^3 合同完全正确 | pass^3 finding 稳定/完全正确 | 模型请求（平均/次） | 工具调用（平均/次） | 输入 / 输出 tokens | 墙钟 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **B0** 长上下文（无工具） | 90.0% (81/90) | 100% | 92.3% (36/39) | 96.0% | 100% | 76.9% | 0.0% | 100% (117/117) | 70.0% (63/90) | 0.0% | 100% / 90.0% | 9（1.0） | 0（0.0） | 24,585 / 24,509 | 92.5s |
| **B1** 逐规则（无核验/负向协议） | 88.9% (80/90) | 100% | 94.9% (37/39) | 97.4% | 100% | 82.1% | 3.3% (3/90) | 100% (132/132) | 82.2% (74/90) | 0.0% | 90.0% / 83.3% | 441（49.0） | 641（71.2） | 1,587,181 / 87,405 | 320.4s |
| **B2a** 证据句柄+核验+负向 | 92.2% (83/90) | 100% | 97.4% (38/39) | 98.7% | 100% | 82.1% | 0.0% | 100% (78/78) | 100% (90/90) | 0.0% | 90.0% / 86.7% | 387（43.0） | 445（49.4） | 1,586,206 / 82,244 | 412.1s |
| **B2** B2a + Critic | 93.3% (84/90) | 100% | 97.4% (38/39) | 98.7% | 100% | 84.6% | 0.0% | 100% (80/80) | 100% (90/90) | 0.0% | 93.3% / 90.0% | 489（54.3） | 450（50.0） | 1,786,461 / 111,913 | 511.4s |

补充：
- 四个系统的通过率类指标（VerdictAcc / P / R / F1 / 类型一致 / 引文/不变量）在相邻对比中 95% CI 基本全部重叠（合同级 bootstrap n=3）；**唯一例外是 B2a 相对 B1 的逐条不变量通过率 +17.78pp（CI 不重叠）**，主要由 B1 的负向覆盖缺失驱动。
- **重复句柄已修复**：重跑后 B2a `verifiedQuoteRate=100%`（78/78）、B2 为 100%（80/80），两者 `invariantPassRate=100%`（90/90）、`unverifiedEvidence=0`、无 `duplicate_handle` / validation error。修复前首轮曾出现 B2a 2 个、B2 1 个 `duplicate_handle`（旧数字 97.5% / 98.7% 已作废，过程见 `FAILURES.md` §7）。
- B0 的逐条不变量 70% 主要来自没有负向证据协议（27 个 missing/prohibition-ok 需要负向覆盖的项全失败），其引文 117/117 事后核验通过、无编造引文；B0 的 `coverageFailureRate=100%` 因为它没有 coverage 摘要（`unknown`），不代表结论错误。
- 全部系统 `pass^3` 合同级完全正确率都是 0%（3 份合同中有任意一条规则不完全一致即不算完全正确）；**B2a/B2 合同级不变量全部通过率均为 100%（3/3）**，finding 稳定/完全正确分别为 B2a 90.0% / 86.7%、B2 93.3% / 90.0%。
- `ablation.json` 的 `run.totalSystemElapsedMs` ≈ 1,336.4s（四系统实际系统运行墙钟合计；B0/B1 为复用结果，B2a/B2 为本次重跑）；`run.durationMs` 925.4s 是最后一次 B2a+B2 重跑/汇总调用耗时；实际逐系统耗时见 `systems.<name>.elapsedMs`（412.1s / 511.4s）。

### 相对上一行的增益与 CI 重叠（核心指标）

| 对比 | VerdictAcc Δ | F1 Δ | Precision Δ | Recall Δ | 类型一致 Δ | 可核验引文率 Δ | 不变量通过 Δ | 模型请求 Δ | 解读 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B1 − B0 | −1.1pp（CI 重叠） | +1.37pp（CI 重叠） | 0（重叠） | +2.56pp（重叠） | +5.13pp（重叠） | 0（重叠） | +12.2pp（重叠） | +432 | B1 工具/检查单价大幅上升；自动指标只有方向性提升且 CI 全重叠 |
| B2a − B1 | +3.33pp（CI 重叠） | +1.33pp（CI 重叠） | 0（重叠） | +2.56pp（重叠） | 0（重叠） | 0（重叠；修复后均 100%） | +17.78pp（**CI 不重叠**） | −54 | 协议带来不变量通过率提升（90/90）与更少请求；分类指标仍 CI 重叠 |
| B2 − B2a | **+1.11pp**（CI 重叠，run 间波动） | **0**（重叠） | **0**（重叠） | 0（重叠） | +2.56pp（重叠，run 间波动） | 0（重叠） | 0（重叠） | **+102（+26.4%）** | Critic 本轮 **90/90 uphold、0 次干预**，未改变任何 finding；B2 略高的准确率来自主 Agent 独立重跑波动，不是 Critic 增益 |

**B2 的 +1.1pp 准确率为何不能归因于 Critic**：重跑中 Critic 对全部 90 条 finding 都返回 `uphold`（0 downgrade / 0 failed），B2 与 B2a 的结果差异完全来自主 Agent 的独立运行波动——
- B2a 误判 2 项：`synthetic-saas-subscription [2/3] acceptance-standard`（判 `ok`，gold `violated` → 检出 FN）、`synthetic-software-development [3/3] ip-ownership`（判 `missing`，gold `violated`，检测仍 TP 但类型不一致）；
- B2 误判 1 项：`synthetic-saas-subscription [1/3] acceptance-standard`（判 `ok`，gold `violated` → 检出 FN）；
- 其余错误（vendor 3/3 `confidentiality-term` `missing` vs `violated`，software 的 `confidentiality-term` 等）两者相同。B2a 与 B2 的检出 P/R/F1 完全相同（P 100%、R 97.4%、F1 98.7%）。

## 3. Critic 去留

- **本轮重跑（最终结果）**：B2 的 Critic 统计 `critic_requests=90`、`upholds=90`、`downgraded=0`、`failed=0`——**没有改变任何 finding**，只增加 102 次主请求之外的模型请求（387→489，+26.4%）与 token。
- **与首轮对照（同一结论，保留审计）**：修复前首轮（见 git 历史与 `FAILURES.md`）Critic 为 90 请求 / 89 uphold / 1 downgrade / 0 failed；唯一降级是 `synthetic-software-development [2/3] unilateral-termination`（gold=`ok`，B2a 判 `ok` 且一致）被误降为 `needs_human(critic_downgraded)`。两轮合计 180 次 Critic 请求：**179 uphold / 1 downgrade（误降级）/ 0 failed，零正收益干预**。
- **没有人工引文支撑率数据**（`humanCitationSupport = not_measured`）。
- **决定**：自动化证据仍显示 **Critic 无增益**——本轮零干预，首轮唯一干预是误降级；重跑看到的 +1.1pp VerdictAcc 是主 Agent 波动且 CI 重叠；成本固定增加（Critic 90 请求，总请求 +102）。因此 **Critic 不进入默认路径**（`configs/models.yaml` 的 `critic.enabled` 保持 `false`、CLI 需显式 `--critic`、B2 不作为默认系统）；在完成人工引文支撑抽检前，**建议下一步直接移除 Critic 模块/入口而不是保留为装饰性开关**（若人工抽检发现 Critic 能显著提高引文支撑率再反悔并记录；当前证据不支持保留）。
- `ablation.json.comparison.criticDecision.recommendation` 写入同一结论；判定逻辑在 `ab36999` 修正：只有出现 `detectionPrecision` / `detectionF1` 增益才提示可能存在 Critic 收益；若 Critic 零干预（requests>0、downgraded=0、failed=0），明确把 B2−B2a 差异归为 run-to-run variance 并给出 keep disabled/remove 建议。
- 说明：Critic 的降级/失败/OutputGuardrail 重试路径仍由 `tests/test_critic.py` 的 FunctionModel 用例保证（真实模型只出现过首轮 1 次 downgrade、两轮 0 次 failed）。

## 4. 复现命令

```powershell
$env:PYTHONPATH = "src;."
# 一次跑四系统（约 25 分钟真实模型时间，900+ 请求；可按系统拆分并复用）
.venv\Scripts\python.exe -m clauselens ablation --systems B0,B1,B2a,B2 --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001 --no-progress

# 分系统执行 + 复用已有结果
.venv\Scripts\python.exe -m clauselens ablation --systems B0 --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001
.venv\Scripts\python.exe -m clauselens ablation --systems B1 --reuse-existing --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001
.venv\Scripts\python.exe -m clauselens ablation --systems B2a --reuse-existing --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001

# 修复重复句柄后强制重跑 B2a / B2（--reuse-existing 会复用已有结果，须先移除旧目录；B0/B1 保留复用）
Remove-Item -Recurse -Force evals\results\ablation-dev-001\systems\b2a, evals\results\ablation-dev-001\systems\b2
.venv\Scripts\python.exe -m clauselens ablation --systems B2a,B2 --reuse-existing --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001 --no-progress
```

## 5. 已知边界

- 3 份合成合同 / 90 个评分项 / 单一模型快照；95% CI 以 3 份合同重采样（cluster bootstrap n=3），区间很宽，除 B2a−B1 不变量外所有相邻分类指标对比均 CI 重叠；不能据此宣称统计显著或泛化。
- 无人工引文支撑率、无真实合同/独立 gold/holdout；`estimatedCostUsd=0`（Go 无 `genai-prices`），成本以请求/token/工具数为代理。
- B0 无工具/无覆盖摘要，B1 无负向协议；二者在 `invariantPassRate` / `coverageFailureRate` 上的低分是系统设计差异而非脚本缺陷。
- 运行时同一 `temperature=0` 模型仍有 run 间结论波动（尤其 `confidentiality-term` 的 `violated/missing`、`acceptance-standard` 的 `ok/violated`、`ip-ownership` 的 `violated/missing`）；B2 与 B2a 是独立运行，比较差异时须结合 Critic 干预数（本轮 0），不能把两个系统的指标差直接当作 Critic 因果效果。
- B0 输出上限需 8192（见失败复盘）；B0 的 10 条 judgments 一次生成，适合本 dev 短合同；未来用更长合同需固定 map-reduce 分块（代码已支持，但 dev 未触发）。
- 实时供应商波动：B2 请求/Token 更多且墙钟更高；成本比较以请求/Token 为准，不按墙钟下结论。
