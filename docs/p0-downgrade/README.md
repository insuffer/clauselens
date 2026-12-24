# P0 降级验证工作区（P0-1D / P0-2D）

本目录按 `合同审查降级版材料包.zip` 的 01–05 文件落地。原则不变：**降级替代 + 诚实标注证据等级，不编造真实用户、真实合同或独立人工 gold。**

证据等级固定为：`真实证据` / `二手证据` / `替代证据` / `确实缺失`。

| 文件 | 对应 | 状态 |
| --- | --- | --- |
| `01-public-research.md` | P0-1D 二手调研（8 条公开来源） | 已完成（二手证据） |
| `02-sop-v0.md` | P0-1D SOP v0（公开审查清单整理） | 已完成（二手证据，待目标用户确认） |
| `03-self-walkthrough.md` | P0-1D 本人走查记录模板 | **待用户完成**（当前确实缺失） |
| `04-embedded-defects.md` | P0-1D 合成埋点缺陷测试报告 | 已完成（替代证据，真实执行记录） |
| `05-timing-table.csv` | P0-1D 计时表（系统耗时已填，人工耗时待用户填） | 部分完成；人工 baseline 待用户 |
| `06-evidence-ledger.csv` | 证据台账（每条结论一行） | 持续更新 |
| `evals/holdout-v1/` | P0-2D silver holdout v1 冻结、标注规范与空白标注表 | 语料已冻结；**待用户两遍盲标 + 裁决** |
| `data/external/p0-holdout-v1/model-annotation/` | 模型第二标注（本地 gitignored 目录） | 已完成 4/4 份、40 项有效性校验 |

## 关联脚本

- `scripts/evaluate_p0_1d_defects.py`：运行合成埋点合同的确定性引擎测试。
- `scripts/fetch_p0_holdout_contracts.py`：从 pinned commit 的 SAMR 公开示范文本镜像下载 4 份未参与此前 dev/调优的新合同到 gitignored `data/external/p0-holdout-v1/`。
- `scripts/prepare_p0_holdout.py`：校验哈希与覆盖不变量、生成 `SHA256SUMS.txt`、`freeze_manifest.json` 与空白标注表（**不运行审查引擎**）。
- `scripts/run_p0_model_annotation.py`：独立提示词调用模型生成第二标注（silver 组成之一，非 gold）。
- `scripts/evaluate_p0_silver_holdout.py`：用户完成标注/裁决后，计算一致性、silver vs 确定性引擎指标（输出带 n 与 silver 声明）。

## 当前硬边界

- 2026-12-24 本人决定最小版：本期只做 1 份合同的 `人工 baseline 计时 + pass1 标注`（同一次完成）；`本人走查`、`pass2 盲标`、`裁决` 延期 P1。在此之前指标为单遍口径、未经 holdout 验证，不得宣称 holdout 结论或提效倍数。
- 本人非法律专业：pass1 为按结构性清单（缺失/矛盾/不对等/模糊）的非专业标注，不判断条款法律效力，身份如实披露；埋点构造 ground truth / CUAD 专家标注是更强的评测依据。
- P0-1D 的 `本人走查` 与 `人工 baseline 计时` 必须由你本人完成，AI 不代替、不虚构。
- P0-2D 的 `pass1 / pass2 / 裁决` 必须由你本人完成（两遍盲标至少间隔 2 天）；模型第二标注已完成，但不得冒充独立人工标注。
- holdout v1 冻结后，首次正式评测要等标注完成后按 `evals/holdout-v1/README.md` 的纪律运行，不能先跑结果再调规则。
