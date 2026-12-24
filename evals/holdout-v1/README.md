# Holdout v1 使用说明与当前状态

## 当前状态（2026-12-24）

- 语料已冻结：4 份新公开示范文本（H01–H04） + 1 份合成埋点合同（H05-EMBED，单独组）。
- 标注表已生成：`annotations-holdout-v1.csv`（40 行，全部 pass/裁决列为空，**待用户填写**）。
- 模型第二标注已完成（本地 gitignored）：`data/external/p0-holdout-v1/model-annotation/model-second-labels.csv`，4 份 ×10 项齐全，4/4 有效；24 条非空 quote 逐字校验 24/24；模型 `openai-chat:deepseek-v4.1-flash`，提示词版本 `p0-2d-model-annotator-v0`（最终有效运行 4 请求；另有一次 H03 max_tokens 截断后调至 8192 重跑）。
- 首次正式评测：**尚未运行**（保持冻结纪律，等用户完成两遍盲标 + 裁决后运行）。

## 用户要做的三件事

1. 打开 `annotations-holdout-v1.csv`，结合 `data/external/p0-holdout-v1/*.docx` 原文，对 40 项填 `pass1_*`。
2. **至少隔 2 天后**，不看 pass1，填 `pass2_*`。
3. 对照 `data/external/p0-holdout-v1/model-annotation/model-second-labels.csv`，逐项填 `adjudicated_verdict` 与 `adjudication_reason`。

## 完成后运行评测

```powershell
$env:PYTHONPATH = "src"
# 1) 先校验标注是否完整（不运行审查引擎）
.venv\Scripts\python.exe scripts/evaluate_p0_silver_holdout.py --check-only
# 2) 运行确定性引擎首次 silver holdout 评测（写入 gitignored data/external/p0-holdout-v1/）
.venv\Scripts\python.exe scripts/evaluate_p0_silver_holdout.py --mode deterministic
```

输出报告将同时给出：pass1/pass2/模型/裁决原始一致率；silver 标注 vs 确定性引擎的 verdict 一致率、风险类 precision/recall、高风险漏检数、系统引用逐字准确率、端到端耗时；样本量 n=40，证据等级：替代证据 / silver set。

## 纪律提醒

- 必须保留 `n=40 项 / 4 份公开示范文本`；嵌入式 10 个埋点缺陷单独报告。
- 不得把 `silver set` 写作 `gold` 或“法律准确率”；结果只反映当前 10 条规则在公开示范文本上的冒烟表现。
- 如果在此之后修改规则/提示词，必须重新说明是第几次 holdout 运行；旧结果不覆盖。
