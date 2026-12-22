# B0 / B1 / B2a / B2 真实模型消融（DEV，3 次重复）

对应 `DESIGN.v0.4.1.md` §7.4（基线与消融矩阵）与 §5.6（Critic 去留）。  
代码：[`src/clauselens/runtime/baselines.py`](../src/clauselens/runtime/baselines.py)（B0/B1）、[`src/clauselens/evaluation/ablation.py`](../src/clauselens/evaluation/ablation.py)（四行对照与表）。  
结果：[`evals/results/ablation-dev-001/`](../evals/results/ablation-dev-001/)（`ablation.json` / `ablation.txt` / `manifest.json` / `systems/{b0,b1,b2a,b2}/`）。

## 1. 设置（公平性约束）

- **数据**：dev split 的 3 份合成合同（`synthetic-software-development`、`synthetic-vendor-purchase`、`synthetic-saas-subscription`），10 条规则 = 30 个 `(合同, 规则)` 评分项/次；**`repeat=3`** → 每系统 9 次合同运行 / 90 个评分项。仍是合成 dev 小样本，**不是 holdout、不是真实合同、不是泛化结论**。
- **模型**：四系统同一模型 `openai-chat:deepseek-v4.1-flash` @ OpenCode Go；`temperature=0`；同一 Playbook（sha256 `635ff41c…`）；同一预算策略（`configs/models.yaml`：单规则 8 请求 / 14 工具调用 / 24 尝试、全局 80 请求、单规则墙钟 90s）。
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
| **B2a** 证据句柄+核验+负向 | 92.2% (83/90) | 100% | 97.4% (38/39) | 98.7% | 100% | 82.1% | 0.0% | 97.5% (78/80) | 97.8% (88/90) | 0.0% | 96.7% / 90.0% | 399（44.3） | 449（49.9） | 1,666,418 / 87,504 | 605.3s |
| **B2** B2a + Critic | 91.1% (82/90) | 100% | 97.4% (38/39) | 98.7% | 100% | 82.1% | 1.1% (1/90) | 98.7% (76/77) | 98.9% (89/90) | 0.0% | 86.7% / 83.3% | 485（53.9） | 446（49.6） | 1,765,795 / 115,393 | 500.7s |

补充：
- 四个系统的通过率类指标（VerdictAcc / P / R / F1 / 类型一致 / 引文/不变量）在相邻对比中 **95% CI 全部重叠**（合同级 bootstrap n=3；唯一例外是 B2a 相对 B1 的逐条不变量通过率 +15.6pp，CI 不重叠，主要由 B1 的负向覆盖缺失驱动）。
- B2a 的 `verifiedQuoteRate=97.5%` 与 B2 的 `98.7%` 不是 Critic 改善引文，而是运行时的 `record_finding` **没有拒绝重复 supporting handle**：独立核验器把同一 `ev_h...` 句柄重复出现计为 `duplicate_handle`（B2a 2 个评分项：software `dispute-resolution [2/3]`、`ip-ownership [3/3]`；B2 1 个：software `late-payment-interest [1/3]`）。重复句柄指向的引文本身有效，但该缺陷使"构造保证 100%"不再是字面成立，已列入待修（应在 `record_finding` 去重或 `ModelRetry` 拒绝重复 handle）。
- B0 的逐条不变量 70% 主要来自没有负向证据协议（27 个 missing/prohibition-ok 需要负向覆盖的项全失败），其引文 117/117 事后核验通过、无编造引文；B0 的 `coverageFailureRate=100%` 因为它没有 coverage 摘要（`unknown`），不代表结论错误。
- 全部系统 `pass^3` 合同级完全正确率都是 0%（3 份合同中有任意一条规则不完全一致即不算完全正确）；B2a/B2 合同级"仅不变量通过"为 66.7%（2/3）。
- `ablation.json` 中 `run.totalSystemElapsedMs` 约 1,518s（四系统实际系统运行墙钟合计；并发 3），`run.durationMs` 仅表示最后一次汇总/复用调用耗时 1.35s；实际逐系统耗时见 `systems.<name>.elapsedMs`。

### 相对上一行的增益与 CI 重叠（核心指标）

| 对比 | VerdictAcc Δ | F1 Δ | Precision Δ | Recall Δ | 类型一致 Δ | 可核验引文率 Δ | 不变量通过 Δ | 模型请求 Δ | 解读 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B1 − B0 | −1.1pp（CI 重叠） | +1.37pp（CI 重叠） | 0（重叠） | +2.56pp（重叠） | +5.13pp（重叠） | 0（重叠） | +12.2pp（重叠） | +432 | B1 工具/检查单价大幅上升；自动指标只有方向性提升且 CI 全重叠 |
| B2a − B1 | +3.33pp（CI 重叠） | +1.33pp（CI 重叠） | 0（重叠） | +2.56pp（重叠） | 0（重叠） | −2.5pp（重叠，重复句柄） | +15.56pp（**CI 不重叠**） | −42 | 协议带来不变量通过率提升与更少请求；分类指标仍 CI 重叠 |
| B2 − B2a | **−1.11pp**（CI 重叠） | **0**（重叠） | **0**（重叠） | 0（重叠） | 0（重叠） | +1.2pp（重叠，重复句柄差异） | +1.1pp（重叠） | **+86（+21.6%）** | Critic 无自动化增益：准确率反而下降、弃权增加、成本上升 |

## 3. Critic 去留

- B2 的真实 Critic 统计（从 9 次 `report.json` 的 usage 汇总）：`critic_requests=90`、`upholds=89`、`downgraded=1`、`failed=0`。
- 唯一一次降级：`synthetic-software-development [2/3]` 的 `unilateral-termination`（gold=`ok`，B2a 判 `ok` 且一致）被 Critic 降为 `needs_human(critic_downgraded)` → B2 的 Verdict 一致率相对 B2a −1.11pp、弃权率 +1.11pp，而检出 P/R/F1 不变（`ok` 与 `needs_human` 都不算风险正例）。
- **没有人工引文支撑率数据**（`humanCitationSupport = not_measured`）；按 DESIGN §5.6/§7.4，若 B2 相对 B2a 在人工引文支撑率和 Precision 上没有可解释增益，应删除 Critic，不保留装饰性组件。
- **本轮决定/建议**：自动化证据显示 **Critic 无增益**（Precision/F1 无变化、VerdictAcc 下降、弃权增加、请求 +86、唯一干预是误降级一个正确 finding，且 B1/早先真实运行均无正收益）。因此 **Critic 不进入默认路径**（`configs/models.yaml` 的 `critic.enabled` 保持 `false`、CLI 需显式 `--critic`、B2 不作为默认系统）；在完成人工引文支撑抽检前，**建议下一步直接移除 Critic 模块/入口而不是保留为装饰性开关**（若人工抽检发现 Critic 能显著提高引文支撑率再反悔并记录；当前证据不支持保留）。`ablation.json.comparison.criticDecision.recommendation` 写入同一结论。
- 说明：Critic 的降级/失败/OutputGuardrail 重试路径仍由 `tests/test_critic.py` 的 FunctionModel 用例保证（真实模型只出现了 1 次 downgrade、0 次 failed；没有人工复核该降级是否正确——从 gold 看它是误降级）。

## 4. 复现命令

```powershell
$env:PYTHONPATH = "src;."
# 一次跑四系统（约 25 分钟真实模型时间，900+ 请求；可按系统拆分并复用）
.venv\Scripts\python.exe -m clauselens ablation --systems B0,B1,B2a,B2 --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001 --no-progress

# 分系统执行 + 复用已有结果（本轮实际执行方式）
.venv\Scripts\python.exe -m clauselens ablation --systems B0 --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001
.venv\Scripts\python.exe -m clauselens ablation --systems B1 --reuse-existing --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001
.venv\Scripts\python.exe -m clauselens ablation --systems B2a --reuse-existing --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001
.venv\Scripts\python.exe -m clauselens ablation --systems B2 --reuse-existing --repeat 3 --max-concurrency 3 --out evals\results\ablation-dev-001
```

## 5. 已知边界

- 3 份合成合同 / 90 个评分项 / 单一模型快照；95% CI 以 3 份合同重采样（cluster bootstrap n=3），区间很宽，所有分类指标相邻对比均 CI 重叠；不能据此宣称统计显著或泛化。
- 无人工引文支撑率、无真实合同/独立 gold/holdout；`estimatedCostUsd=0`（Go 无 `genai-prices`），成本以请求/token/工具数为代理。
- B0 无工具/无覆盖摘要，B1 无负向协议；二者在 `invariantPassRate` / `coverageFailureRate` 上的低分是系统设计差异而非脚本缺陷。
- 运行时重复 handle 缺陷会影响所有系统的 `verifiedQuoteRate` / `invariantPassRate`（B1 未出现重复；B2a/B2 出现）；修复后需重跑相应系统。
- B0 输出上限需 8192（见失败复盘）；B0 的 10 条 judgments 一次生成，适合本 dev 短合同；未来用更长合同需固定 map-reduce 分块（代码已支持，但 dev 未触发）。
- 实时供应商波动：B2 请求/Token 更多但墙钟低于 B2a；成本比较以请求/Token 为准，不按墙钟下结论。
