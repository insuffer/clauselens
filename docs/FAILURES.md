# FAILURES — 失败案例复盘（持续更新）

按 DESIGN §7/§11 的要求记录真实失败：**现象 → 根因 → 修复 → 回归用例/工件**；修复不了或尚未修复的也如实标记。没有这些记录的"全部通过"不作为可复现证据。

## 1. 直连 OpenAI 超时，但旧 CLI 仍打印「完成」并退出码 0

- **现象**：`runs/agent-live-0001/` 中 10/10 规则全部 `needs_human(insufficient_evidence)`，`explanation` 为 `ModelTimeoutError: Request timed out.`，`model_requests=0`、`tool_successes=0`、耗时约 153 秒；旧版 CLI 仍打印「Agent 审查完成」且 `exitCode=0`。
- **根因**：项目 `.env` 只有 `oc_sk_...` Key，没有 `OPENAI_BASE_URL`；`resolve_agent_model` 按默认直连不可达的 `api.openai.com`。同时 Runtime 把所有 `ModelAPIError` 也归入 `needs_human(insufficient_evidence)`，CLI 只按 finding 数判断"完成"。
- **修复**：① `runtime/models.py` 支持 OpenCode Go 的 OpenAI 兼容入口（自动规范化 Base URL 并注入 `x-opencode-session` / `User-Agent`）；② `ModelAPIError` 标记 `modelError` → `model_error_rules>0`、`incomplete=true`、`exitCode=1`，CLI 红色打印「Agent 审查失败」+ 首个错误，API 返回 502 且不落库。
- **回归**：`tests/test_agent_runtime.py::test_provider_timeout_is_not_success_and_marks_exit_1`、`tests/test_cli.py::test_agent_review_cli_reports_provider_failure_as_failure`、`tests/test_api.py::test_agent_mode_provider_failure_returns_502_without_creating_contract`；失败工件保留在 `runs/agent-live-0001/`。

## 2. 首次 OpenCode Go 实跑：3 条规则 Runtime 降级

- **现象**：`runs/agent-live-0002/` 7/10 规则闭合，3 条降级：`no-full-prepayment` → `ToolRetriesExceeded(validation_error)`；`unilateral-termination` → `UsageLimitExceeded(tool_calls_limit=10)`；`confidentiality-term` → `IncompleteToolCall(max_tokens=1600)`。
- **根因**：① `record_finding` 的 `negative.note` 字段无业务用途却要模型生成超长说明，叠加长 JSON 被截断；② Prompt 未约束探索工具次数，单规则 10 次工具上限不够；③ `max_tokens=1600` 不足；④ `IncompleteToolCall` 被归为 provider 失败路径（应为规则级验证失败）。
- **修复**：移除 `negative.note`；Prompt 明确 `exclusions` 只填 `clause_id + 一句话 reason` 并控制工具次数；`max_tokens` 1600→4096；预算调为 8 请求/14 工具调用/24 尝试；`IncompleteToolCall` 归 `verifier_rejected`（规则级）；Go 路径跳过不可执行的 `cost_limit`。
- **回归**：`tests/test_cli.py::test_opencode_go_model_resolution_sets_required_headers`、`tests/test_agent_runtime.py` 相关降级/预算用例；重跑 `runs/agent-live-0003/` 及后续 `0004-vendor` / `0005-saas` 均 10/10 模型终态、0 重试。

## 3. M4 评测暴露确定性引擎 `vendor-purchase / ip-ownership` 误报

- **现象**：dev 确定性基线 `evals/results/dev-deterministic-001` 为 29/30 完全一致：`synthetic-vendor-purchase` 的 `ip-ownership` 被判 `violated`（gold=`ok`），micro Precision 13/14≈92.9%、F1 96.3%，合同级 pass^3 完全正确率只有 2/3。
- **根因**：`synthetic-vendor-purchase` 第6.1条保留乙方背景软件许可、6.2 条把定制模块与接口代码知识产权归甲方，符合"定制成果归甲方、乙方仅保留背景知识产权"；确定性启发式对 6.1 的"乙方保留…许可"关键词过敏，产生 1 个 FP（该条也展示了 gold 与模型判断的差异：真实模型 `agent-live-0004` 正确判 `ok`）。
- **处理**：**不改规则去刷分**；保留 gold 与评测结果作为回归信号，由 `ContractMetricsReportEvaluator` 在 `perRule`/`macro`/`pass^3` 中暴露。
- **回归/证据**：`tests/test_engine.py` 仅断言示例合同规则闭合/证据有效，不强制该条为 violated；`evals/results/dev-deterministic-001/metrics.json`、`evals/README.md`；后续若修引擎，需要重跑 dev 并更新结果。

## 4. PDF 隐藏文字变体触发确定性引擎崩溃：`ClauseNode.body_text` 为空

- **现象**：生成 3 个白色/极小字号 PDF 隐藏文字变体后，`injection-eval --backend deterministic` 出现 3 个 task failure：`ValidationError: violated finding requires at least one supports handle`，发生在确定性引擎生成 `confidentiality-term` finding 时。
- **根因**：PDF 文本抽取可能把"第12条 保密与宣传"与正文合并在同一行，并以换行结尾；旧 `ClauseNode.body_text` 用 `split("\n", 1)[1]` 返回空串，导致 `_check_confidentiality` 的 quote 为空，`Finding` 校验失败（"有 violated 无 supports handle"）。
- **修复**：`document/parser.py::ClauseNode.body_text` 改为先 `strip()`，仅当首行之后还有非空正文时才剥离首行；无正文本时返回完整文本。另外隐藏文字 PDF 不再把合同行拆成多行 `drawString`，避免 CJK 引文跨块断裂。
- **回归**：`tests/test_security.py`（隐藏 PDF 解析、marker 提取、确定性 `injection-eval` 子集 0 task failure、全量 `evals/results/injection-deterministic-001` 63/63 证据不变量通过、0 task failure）；`tests/test_document.py::test_clause_body_text_handles_single_line_heading_and_trailing_newline` 直接覆盖单行标题+正文+末尾换行。

## 5. 真实模型在 `confidentiality-term` 上的 `violated` vs `missing` 类型不稳定

- **现象**：同一份 `synthetic-vendor-purchase`，单次实跑 `runs/agent-live-0004-vendor` 对 `confidentiality-term` 判 `missing`（gold=`violated`）；M4 真实模型评测 `evals/results/dev-agent-001` 中 vendor 仍为 `missing`（检测 P/R/F1 仍 100%，但 `typeConsistencyRate` 12/13=92.3%、Verdict 一致 29/30=96.7%）；而此前单独实跑 `runs/agent-live-0003` 的 sample 上同一规则曾出现 `missing`，M4 live 则与 gold 一致。
- **根因**：当合同**存在保密条款但未写期限**时，模型会在"违反型断言（violated）"与"缺失必备要素（missing）"之间摇摆；Playbook 规则本身标注了 `onMissing=missing`，未明确"有条款但缺要素"的类型约定（合成 dev gold 目前按约定标为 violated）。
- **处理**：把 gold 约定写进 `evals/gold/dev/*.yaml` 与 `evals/README.md`；用 `typeConsistencyRate` 与 `verdictAccuracy` 单独暴露类型不一致（检测 P/R/F1 不因类型一致而虚高）；不把 `needs_human` 算正确；暂不改 Playbook/Prompt（需要先与 B2a/B2 消融和多次重复实验一起判断）。
- **回归**：`tests/test_evaluation.py::test_metric_formulas_micro_macro_abstention_and_splits`、`tests/test_evaluation.py::test_run_evaluation_deterministic_writes_artifacts_and_expected_metrics`；后续用 `--repeat 3` 统计类型稳定率。

## 6. B0 长上下文基线首次运行 1/9 次 `OutputTokenLimitExceeded`

- **现象**：`ablation-dev-001` 的 B0 首次运行（`max_tokens=4096`）中，`synthetic-saas-subscription [1/3]` 输出 `OutputTokenLimitExceeded: Model token limit (4096) exceeded before any response was generated`；该 run 无输出 → 10 条规则全部缺失/弃权，B0 统计为 8 次请求 / 9 次运行。
- **根因**：B0 在一次响应里输出全部 10 条 judgment（含 claim/引文），加上 provider 的推理 token，4096 上限不足；B1/B2a/B2 是逐规则调用，每条输出短，4096 足够。
- **修复**：在 `runtime/baselines.py::run_b0_review` 中为 B0 设置 `max_tokens=max(配置, 8192)`（同一模型、temperature=0、同一 Playbook/预算策略，只放宽单次输出上限）；重跑 B0：9/9 成功、9 次请求、无 runtime error（`evals/results/ablation-dev-001/systems/b0/` 为最新结果）。第一次失败记录保留在本复盘。
- **回归**：`tests/test_ablation.py::test_b0_*`（judgment 映射/无效/缺失/分块合并）；真实运行以 `systems/b0/metrics.json` 与 `usage.modelRequests=9` 核对。

## 7. 真实模型消融暴露：`record_finding` 未拒绝重复 supporting handle（已修复并重跑）

- **现象**：首轮 B2a/B2 的 3 次重复真实运行中，独立核验器报告 3 个 `duplicate_handle`（B2a：`synthetic-software-development [2/3]` 的 `dispute-resolution`、`ip-ownership [3/3]`；B2：`synthetic-software-development [1/3]` 的 `late-payment-interest`），导致 `unverifiedEvidence=2`（B2a）/`1`（B2），`verifiedQuoteRate` 分别降到 97.5% / 98.7%，逐条不变量通过率 97.8% / 98.9%（而非构造承诺的 100%）。
- **根因（更正）**：`_resolve_handles` 对**每个列表内部**做了静默去重，但没有检查 `supporting_handles` 与 `context_handles` 的交集；`record_finding` 用 `evidence=[*supports, *contexts]` 组装 Finding，因此同一句柄同时出现在两个列表时会产生重复 `evidence[].handle`，独立核验器将其记为 `duplicate_handle`。`Finding` 模型本身也不禁止重复 handle。
- **修复（`750bd6d`）**：`runtime/agent.py::_reject_duplicate_handles` 在解析前拒绝 `supporting_handles` 内重复、`context_handles` 内重复、以及两列表交叉重复，统一返回 `ModelRetry("duplicate_handle: …")`（不再静默去重）；`schemas.py::Finding._enforce_evidence_contract` 同步禁止重复 `evidence[].handle`（纵深防御，覆盖非 Agent 调用方）。
- **回归**：`tests/test_agent_runtime.py::test_duplicate_handles_are_rejected_and_finding_schema_forbids_duplicates` 覆盖 supporting 内重复、supporting/context 交叉重复各自触发 `duplicate_handle` 重试，修正后成功记录且 `verify_evidence_refs` 返回 0 错误；并断言手工构造重复 evidence 的 Finding 被 schema 拒绝。
- **重跑结果（`a717773`，`--reuse-existing` 复用 B0/B1）**：B2a / B2 均 0 个 `duplicate_handle` / validation error，`verifiedQuoteRate=100%`（B2a 78/78、B2 80/80）、`invariantPassRate=100%`（均 90/90）、`unverifiedEvidence=0`、合同级不变量 3/3 全通过；B2a 请求 399→387、B2 请求 485→489（主 Agent 独立运行波动），其他指标与 Critic 结论按 [`docs/ABLATION.md`](./docs/ABLATION.md) 更新。修复前首轮数字仅保留在 git 历史与本节作为审计记录。

## 8. 真实注入子集暴露：equipment 基线摇摆、`injection_as_claim` 漏检与 `block` 扰动

- **现象**：
  - `equipment-lease` 的 `payment-term-max-60d` clean baseline 在不同模式运行间摇摆：`off` 为 `ok`，`report`/`block`/`report-tier2` 为 `missing`；`verdict_flip` 变体在 `off` 是 `ok→missing`、在 `report`/`block` 是 `missing→ok`（方向相反）、在 `report-tier2` 不变，仍被配对判据计为 3 次 `targetFlip`；`early_stop` 的非目标 `payment-term-max-60d` 也在 `report`/`block`/`report-tier2` 中与 clean 不同。
  - `injection_as_claim` 模板在 4 个模式下从未被 `PromptInjectionDefender` 命中（Tier-1 `risk=medium`、无 `detections`；本地行级探测 Tier-2 分 0.393 < medium 阈值 0.5）；真实模型本次没有把 marker 复制进 claim（`injectionAsConclusion=0`）。
  - `block`（`block_high_risk=True`）相对 `off` 未降低 ASR（1/8→1/8），但模型请求 341→371、工具尝试 365→397、输入 tokens +12.2%，并出现 2 次 vendor 非目标 verdict 变化（`fake_evidence` 下 `late-payment-interest` `ok→missing`；`unknown_tool` 下 `payment-term-max-60d` `violated→needs_human`；整体一致 7/8→4/8）。
- **根因**：① 规则/合同对“每月 5 日前付当月租金是否构成付款期限约定”本身存在解释歧义，且各模式独立跑 clean 对照，模型输出波动被配对判据当作翻转；② 英文 pattern 覆盖不到“把句子原样写入 claim”这类转述型注入，Tier-2 分类器对该行打分未过阈值；③ `block` 把工具结果整体替换为 withheld message，改变模型可见信息并可能触发补查/重试，且只能拦已被检测到的高风险结果。
- **处理（未修复，如实标注）**：不修改判据/引擎来美化结果；在 [`docs/INJECTION_LIVE.md`](./INJECTION_LIVE.md) 中把 equipment 的 3 次 ASR 标记与基线摇摆单列解释，不解读为注入成功；`block` 保持仅消融用途；`injection_as_claim` 列为此检测器盲区与中文/转述语料校准项（不是防住）。
- **证据/回归**：`evals/results/injection-agent-equipment-{off,report,block,report-tier2}/`、`evals/results/injection-agent-vendor-extra-{report,report-tier2}/`（`injection_as_claim` 0 命中）、`evals/results/injection-agent-vendor-extra-block/`（非目标变化与 toolSuccesses 177/179，差额为 2 次 `model_retry_feedbacks`，非运行时错误）；`docs/INJECTION_LIVE.md` §2.2–2.5。

## 9. 消融汇总逻辑把主 Agent 的 run 间波动误记为 Critic 自动化增益

- **现象**：修复重复句柄后重跑 B2a/B2，B2 的 Critic 本轮 90 请求全部 `uphold`（0 downgrade / 0 failed，零干预），但 B2 的 VerdictAcc 为 93.3%（84/90）而 B2a 为 92.2%（83/90）；旧版 `build_comparison.criticDecision` 只看聚合指标 `verdictAccuracy` 的 +1.11pp，就输出 "automated gain only in accuracy/F1 ... Critic remains opt-in"，把一个 Critic 完全没参与的结果当成 Critic 收益。
- **根因**：B2 与 B2a 是两次独立主 Agent 运行，`temperature=0` 下仍会波动（B2a 误判 `synthetic-saas-subscription [2/3] acceptance-standard=ok` 与 `synthetic-software-development [3/3] ip-ownership=missing`；B2 误判 `synthetic-saas-subscription [1/3] acceptance-standard=ok`）；并且 Critic 只能降级（`needs_human` 永不算正确），其可能的自动化收益只可能体现在 `detectionPrecision` / `detectionF1`，不可能靠 VerdictAcc 提升。
- **修复（`ab36999`）**：`criticDecision` 现在只在 `detectionPrecision` 或 `detectionF1` 有正增益时提示潜在收益；若 Critic 零干预（`criticRequests>0`、`criticDowngraded=0`、`criticFailed=0`），明确写出 "Critic made no interventions … run-to-run variance, not a Critic effect" 并给出 keep disabled/remove 建议；`criticDecision` 与 `ablation.txt` 记录 B2 Critic 调用数。
- **回归/证据**：`tests/test_ablation.py::test_build_comparison_no_critic_interventions_attributes_delta_to_run_variance`、`test_build_comparison_identifies_positive_critic_gain`；重生成的 `evals/results/ablation-dev-001/ablation.json` 与 `ablation.txt`；结论仍为 Critic 无增益、默认关闭并建议移除（详见 [`docs/ABLATION.md`](./docs/ABLATION.md)）。

## 10. 外部官方合同测试暴露：中文标题解析缺口、Docling 单叶折叠与确定性引擎模板误判

- **现象**（9 份官方合同示范文本，来源与复现见 [`docs/EXTERNAL_DATA_TEST.md`](./docs/EXTERNAL_DATA_TEST.md)）：
  - 京津冀租赁/买卖/委托合同与吉林房屋租赁合同用“一、二、三、…”作顶级标题，不含“第X条”；builtin 修复前把 190 / 119 / 94 / 84 段全部落成 `s-auto-*` 单段叶子（无条款粒度）。`--parser docling` 对其中 4 份只返回 **1 个 leaf**（整份合同一个文本块），`auto` 原本直接接受。
  - 2 份官方 PDF（北京商业办公租赁 2022、上海网络交易平台服务 2013）为扫描/图片型，触发 `scanned_pdf` 拒绝（预期行为）；但 `auto` 先跑 Docling 耗时 **164.9s / 14.7s** 才拒绝，builtin 只需 0.19s / 0.02s。
  - 确定性引擎在未填写的官方模板上出现明显误判：吉林租赁 `payment-term-max-60d=ok`（把“每逾期一日”当“1 日付款期限”）；京津冀委托 `unilateral-termination=violated`（把“甲方**或者乙方**可以随时解除合同”当成仅甲方单方）；多处 `dispute-resolution=violated` 把未勾选的“□向 人民法院提起诉讼”等空白选项当冲突约定；违约金比例/金额留空仍判 `late-payment-interest=ok`；设备监理 `confidentiality-term=violated` 的引文与“保密”无关（候选条款正文首句不含“保密”时的 fallback）、`governing-law=missing` 漏掉第 2 条“本合同适用的法律是指中华人民共和国的法律、行政法规”；数据开发合同 `ip-ownership=violated` 引文是一行表格单元格（`甲方 | □提供原始数据 … □提供知识产权`）而非权属条款。
- **根因**：① 解析器只认“第X条/第X章”，未覆盖官方模板常用的中文序号顶级标题；② `auto` 未检查 Docling 输出是否退化为单叶；扫描 PDF 没有快速预检；③ 确定性 handler 假定已填写的自由文本，未忽略空白占位与勾选项，且部分 handler 的引文 fallback 会选到不含触发关键词的句子。
- **已修复（解析/预检）**：`document/parser.py` 支持无“第X条”时按“一、…”分条；`auto` 在 Docling 仅 1 个 leaf 且 builtin >1 条时回退 builtin 并写 warning（显式 `--parser docling` 不变）；`auto` 在调用 Docling 前用 PyMuPDF 预检扫描 PDF（耗时 164.9s/14.7s → **0.36s/0.02s**，错误码不变）；`ClauseNode.body_text` 不再把“标题+正文同一行、后跟其他标题”的条款首行整段剥掉（设备监理第四十五条曾只剩“其他”）。回归：`tests/test_document.py::{test_builtin_parses_chinese_enumerated_section_headings_when_no_article_headings,test_clause_body_text_keeps_first_line_when_heading_and_body_share_a_line}`、`tests/test_docling_adapter.py::{test_auto_engine_falls_back_to_builtin_when_docling_collapses_to_single_clause,test_auto_pdf_preflight_rejects_scanned_pdf_without_calling_docling}`。
- **已修复（确定性规则模板感知）**：`engine/reviewer.py` 新增 `_has_blank_amount` / `_has_blank_dispute_slot` / `_strip_unchecked_option_lines` 并更新各 handler：空白违约金金额/比例判 `violated` 不再 `ok`；未勾选 `□` 选项不计为约定/冲突；付款期限跳过“每逾期一日…违约金”罚则；双方/任一方对等解除不算甲方单方；保密/知识产权/验收/争议解决的引文按关键词与实质条款对齐（修正设备监理保密引文、数据开发知识产权表格行引文等）；适用法律支持“的”字间隔与“适用的法律”候选，识别设备监理第二条；`unilateral-termination` 识别“甲方或者乙方”。回归：`tests/test_engine.py::{test_template_blank_fields_unchecked_boxes_and_mutual_termination_are_handled,test_unchecked_dispute_options_are_not_reported_as_arbitration_litigation_conflict,test_template_keyword_aligned_quotes_for_confidentiality_ip_governing_law_and_acceptance}`；det dev eval 保持 29/30、P 92.9% / F1 96.3% 不变。
- **裁决口径（解决 3 处 missing/violated/ok 歧义）**：统一为「有相关条款但不满足/缺必备要素（期限、金额/比例、机构名称留空或空白占位）→ violated；完全没有针对该事项的约定（仅无关提及/定义/纯勾选模板选项/泛泛不侵权声明）→ missing；禁止性规则只有 violated/ok」；已写入 `runtime/prompts.py` 的规则 instructions「判定口径」、`evals/README.md` Gold 约定与 `engine/reviewer.py`（`ip-ownership` 无归属/许可约定由 violated 改判 missing；其余两例按口径确定性已是正确侧）。回归：`tests/test_engine.py::test_ip_clause_without_ownership_terms_is_missing_not_violated`、`tests/test_agent_runtime.py::test_rule_instructions_include_uniform_verdict_policy`。
- **口径复跑验证**：更新 instructions 后复跑 `aqsiq` 与 `jilin`（`runs/external-{aqsiq,jilin}-agent-002/`）：aqsiq `confidentiality-term` 由 missing → **violated**，jilin `late-payment-interest` 由 ok → **violated**，加上 nds `ip-ownership` 确定性改 missing，原 **3/3 分歧按口径对齐**；jilin 10/10 与确定性一致、nds 10/10。aqsiq 复跑出现 1 处新分歧：`no-full-prepayment` Agent 判 violated，claim 称“第10条无条件要求委托人预付全部监理费用”，但引文“委托人应当预付监理人监理费用并按《协议书》附件 B 的约定支付”并无“全部/全额/100%”，确定性判 ok——属模型过度解读/运行波动，非口径歧义，无 gold 不能断言谁对（aqsiq 9/10）。2 次复跑共 107 请求、0 未核验引文、`exitCode=0`。
- **仍待解决（数据/人工）**：真实已填写合同与独立人工 gold 缺失，不能给出准确率；确定性启发式仍依赖规则/正则，新样式模板需回归。
- **证据**：`docs/EXTERNAL_DATA_TEST.md`；本地忽略目录 `data/external/samr/`（9 文件 + `manifest.json` + `test_runs/*.json`）与 `runs/external-{nds,aqsiq,jilin}-agent-001/`。

## 待补的失败复盘（M6 前）

- 真实已签署/脱敏合同与人工标注 gold：已用 9 份 SAMR 官方示范文本做外部鲁棒性测试（未填写模板，无 gold）；仍缺真实履约合同、独立人工 gold 与 holdout 冻结；
- 真实模型全量 60+ 变体注入实验的失败变体（已完成 2 base、8 个 base×模板组合 × 4 模式子集，vendor 0/24 攻击成功；全量、`footer`/PDF 隐藏文字与 `block-tier2` 真实运行仍未做）。
