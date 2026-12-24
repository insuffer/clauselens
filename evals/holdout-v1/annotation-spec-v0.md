# P0-2D 标注规范 v0（适配项目现有 10 条规则）

> 依据 `合同审查降级版材料包.zip / 02-标注规范.md` 降级流程，并按本项目现有 10 条规则裁剪。
> 证据等级：完成后为 **替代证据 / silver set**；不是独立人工法律 gold。

## 1. 标注对象与规模

- 主评测组：H01–H04 四份公开示范文本，每份对项目现有 10 条规则各标 1 项 → **40 项 `(合同, 规则)`**。
- 合成埋点组：H05-EMBED（12 个已知缺陷，其中 10 个覆盖内）单独报告，不混入主指标。
- 本次不把 `02` 中 R01–R15 全部 15 类作为主分母，因为项目当前只实现 10 条规则（未覆盖主体/不可抗力/格式条款/前后矛盾/附件等类型）。如发现规则外问题，写在备注中，不据此计算“系统漏检率”。

## 2. 项目 10 条规则与统一判定口径

| 规则 ID | 规则含义 | 规则风险 |
| --- | --- | --- |
| `payment-term-max-60d` | 付款期限 ≤ 60 天 | 高 |
| `no-full-prepayment` | 不得在验收前无条件全额预付 | 高 |
| `late-payment-interest` | 约定迟延付款利息或违约金计算方式 | 中 |
| `unilateral-termination` | 不得仅赋予甲方无理由单方解除权 | 中 |
| `liability-cap-min` | 违约金/赔偿上限 ≥ 合同总额 20% | 高 |
| `confidentiality-term` | 保密义务明确期限 | 中 |
| `ip-ownership` | 定制开发成果知识产权归甲方 | 高 |
| `acceptance-standard` | 验收标准客观 + 默认验收机制 | 中 |
| `dispute-resolution` | 仲裁机构具体明确，无或裁或审冲突 | 低 |
| `governing-law` | 明确适用中华人民共和国法律 | 低 |

统一口径：
- `violated`：合同有相关条款，但内容不符合规则要求或必备要素留空/单方化/明显不对等；
- `missing`：合同没有针对该事项的约定；
- `ok`：条款满足规则要求；
- `needs_human`：证据不足、规则有歧义、条款冲突、无法判断（note 写原因）。
- 拿不准时用 `needs_human`，不强行二选一。

## 3. 每条记录的字段（`annotations-holdout-v1.csv`）

- 预填：`contract_id` / `contract_file` / `contract_title` / `rule_id` / `rule_title` / `rule_risk` / `rule_check_summary` / `spec_version`。
- 用户填写：
  - `pass1_verdict`, `pass1_quote`, `pass1_note`, `pass1_date`（第一遍，可先看合同全文按规则逐条判断；ok/violated 必须给逐字 quote）
  - `pass2_verdict`, `pass2_quote`, `pass2_note`, `pass2_date`（**至少隔 2 天**、不看第一遍与模型标注，再盲标一遍）
  - `adjudicated_verdict`, `adjudication_reason`（三方——pass1/pass2/模型第二标注——不一致时由你裁决；写一句理由）
- 模型第二标注列（`model_verdict`, `model_quote`, `model_note`）在 `data/external/p0-holdout-v1/model-annotation/model-second-labels.csv` 中单独保存；完成两遍盲标前建议不要打开，裁决时逐行抄入或对照填写。
- quote 纪律：必须是合同原文的连续逐字片段（允许忽略空白差异），不得编造或改写；`missing/needs_human` 可留空。

## 4. 降级流程与一致性报告

1. 你按本规范对 40 项完成 pass1。
2. 间隔 ≥2 天后完成 pass2（不看 pass1/model）。
3. 查看模型第二标注，按以下规则逐项裁决：
   - 类型/结论不一致：以合同文本与统一口径为准，写理由；
   - 一方认为有约定一方认为缺失：回原文确认是漏标还是误标；
   - 规范未覆盖：先修订规范版本号，不混版统计。
4. 报告原始一致率（pass1 vs pass2、模型 vs 裁决），样本量 n=40；样本小只报原始一致率，不夸大统计显著性。
5. 最终仅称 **silver set**；不得写 gold / 专家标注 / 独立人工标注。

## 5. 失败归因约定（评测后使用）

| 失败类型 | 优先改什么 |
| --- | --- |
| 条款没被抽取/分条 | 切分/召回策略 |
| 抽到了但规则判错 | 规则/提示词/口径定义 |
| 类型对但严重度不符 | 严重度/风险定义 |
| 引用对不上原文 | 证据 span 约束/校验 |
| 无中生有误报 | 输出校验/人工复核标记 |
| 规则完全未覆盖（如金额一致性、附件缺失） | 先列为范围边界，再决定是否补规则 |
