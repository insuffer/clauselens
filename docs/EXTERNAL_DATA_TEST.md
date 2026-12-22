# 外部官方合同数据测试（SAMR 合同示范文本，本地测试记录）

对应路线图里“找真实/公开数据测试”的一项：从公开渠道找了一组**中国官方合同示范文本**，跑解析（builtin / Docling / auto）、确定性引擎与真实模型 Agent，记录有效结果和暴露的问题。  
**这不是 gold 评测集，也不是法律准确性结论**：没有独立人工 gold，合同是未填写的官方模板；所有原始外部文件放在 `data/external/samr/`（`data/` 已 gitignore，未提交到本仓库），仓库只保留可复现的抓取脚本、修复与测试、本报告。

## 1. 数据来源与选择

- **选择**：先看了三条公开数据路线——CUAD（英文真实商业合同，需另行下载 `data.zip`）、CCL-DRR（中文条款-法条风险数据集，MIT，clause 级生成文本）、以及全国合同示范文本库镜像。最后选 **国家市场监督管理总局合同示范文本库**（公开官方模板）的 GitHub 镜像 [`xyaini/samr-contract-templates`](https://github.com/xyaini/samr-contract-templates)：中文、官方发布、合同类型与本项目规则相关（租赁/买卖/委托/数据开发/设备监理/承揽），且是完整合同文档而不是单条 clause。
- **许可与保存**：镜像仓库本身未声明额外许可证，文本是官方发布的合同示范文本；仅保存在本地忽略目录 `data/external/samr/`，**不提交到仓库**。抓取脚本记录 pinned commit（`7d2bc7fd8668daa7387b3871ab5fe9062f45f1c5`）、上游路径与 SHA-256 到 `data/external/samr/manifest.json`。
- **样本（9 个文件，7 DOCX + 2 PDF）**：
  - `data/external/samr/nds-data-development-2025.docx` — 数据融合开发合同（国家数据局、市场监管总局 2025 版，第1–14条 + 8 张表，5658 字符）
  - `data/external/samr/aqsiq-equipment-supervision-2010.docx` — 设备监理合同（国家质检总局、国家工商总局 2010 版，69 条，6084 字符）
  - `data/external/samr/jilin-house-lease.docx` — 吉林省房屋租赁合同（示范文本）
  - `data/external/samr/jingjinji-lease-2023.docx` — 京津冀地区租赁合同（2023 版）
  - `data/external/samr/jingjinji-industrial-goods-sale-2023.docx` — 京津冀地区工业品买卖合同（2023 版）
  - `data/external/samr/jingjinji-commission-2024.docx` — 京津冀地区委托合同（2024 版）
  - `data/external/samr/chenglan-2000.docx` — 承揽合同（国家工商总局 2000 版）
  - `data/external/samr/beijing-office-lease-2022.pdf` — 北京市商业办公房屋租赁合同（2022 版，**图片/扫描型 PDF**）
  - `data/external/samr/shanghai-online-platform-service-2013.pdf` — 上海市网络交易平台经营服务合同（2013 版，**扫描型 PDF**）
- **复现抓取**：`python scripts/fetch_external_contracts.py`（首次需要联网；`--force` 可重下）。

## 2. 解析测试：真实模板暴露的中文标题、Docling 单叶、多行条款与扫描 PDF 预检

### 2.1 已修复的问题

1. **中文序号顶级标题（一、二、三、…）不被识别**：京津冀三份模板与吉林租赁合同用“一、租赁期限”这类顶级标题而不是“第X条”。修复前 builtin 解析把它们拆成逐段叶子（无条款粒度）：

   | 合同 | 修复前 builtin 叶子数（全 auto） | 修复后 builtin 条款数 | 修复后 auto 采用引擎 |
   | --- | --- | --- | --- |
   | `jilin-house-lease.docx` | 190 | 21 | builtin（Docling 仅 1 条 → 回退） |
   | `jingjinji-lease-2023.docx` | 84 | 15 | builtin（回退） |
   | `jingjinji-industrial-goods-sale-2023.docx` | 94 | 20 | builtin（回退） |
   | `jingjinji-commission-2024.docx` | 119 | 14 | builtin（回退） |

2. **Docling 把部分官方合同折叠成 1 个条款**：对上述 4 份合同，`--parser docling` 直接返回 1 个 leaf（整份合同一个文本块）。修复：`auto` 模式下若 Docling 只产出恰好 1 个 leaf、而 builtin 能产出 >1 个条款，则回退 builtin 并记录 warning；显式 `--parser docling` 保持原样。
3. **标题与正文同一行的条款被 `body_text` 截空**：设备监理合同 `第四十五条 当事人可以…起诉。\n其他` 首行同时含标题与正文（且后一行是下一章标题），旧 `body_text` 剥离首行后只剩“其他”，导致争议解决条款在确定性引擎里被漏检。现在只有首行短且不含句末标点（`。；！？`）时才当作标题行剥离。
4. **扫描 PDF 的 auto 快速预检**：2 份官方 PDF 为扫描/图片型，`scanned_pdf` guard 拒绝（预期行为，不生成“缺失”结论）。修复前 `auto` 先跑 Docling 再回退拒绝，Beijing PDF 耗时 **164.9s**、Shanghai PDF **14.7s**；现在 `auto` 在调用 Docling 前用 PyMuPDF 做文本密度预检，直接拒绝，实测 **0.36s / 0.02s**（builtin 0.19s / 0.02s），错误码与 `pages` 不变。
5. **DOCX 表格行被当作条款正文**：知识产权规则曾引用“甲方 | □提供原始数据 … □提供知识产权 …”这样的勾选表格行作为权属条款证据；现规则层过滤仅含 `□` 选项的行并要求真实权属/版权表述。

### 2.2 修复后 auto 解析结果

| 文件 | auto 引擎 | 条款/叶子数 | 备注 |
| --- | --- | --- | --- |
| `nds-data-development-2025.docx` | docling | 16（builtin 15） | 自动测试首选 Docling |
| `aqsiq-equipment-supervision-2010.docx` | docling | 85（builtin 69） | 同上 |
| `chenglan-2000.docx` | docling | 15（builtin 13） | 同上 |
| `jilin-house-lease.docx` | builtin | 21 | Docling 1 条 → 回退 builtin |
| `jingjinji-lease-2023.docx` | builtin | 15 | 同上 |
| `jingjinji-industrial-goods-sale-2023.docx` | builtin | 20 | 同上 |
| `jingjinji-commission-2024.docx` | builtin | 14 | 同上 |
| `beijing-office-lease-2022.pdf` | — | 拒绝 | `scanned_pdf`，auto 0.36s（修复前 164.9s） |
| `shanghai-online-platform-service-2013.pdf` | — | 拒绝 | `scanned_pdf`，auto 0.02s（修复前 14.7s） |

原始解析/确定性测试明细在 `data/external/samr/test_runs/deterministic-external.json` 与 `auto-parse.json`（均未跟踪）。

## 3. 确定性引擎测试（builtin 解析，7 份可解析 DOCX）

形式指标：7 份全部产出 10 条 finding（无崩溃、无 `runtime_error`），逐条 `verify_evidence_refs` 未核验数均为 **0**，确定性 review 单份 2–64ms。修复后 verdict 分布：

| 合同 | missing / ok / violated（修复前 → 修复后） | 关键变化 |
| --- | --- | --- |
| `nds-data-development-2025.docx` | 5 / 2 / 3 → **5 / 3 / 2** | 保密期限识别“直至信息公开” → ok；`ip-ownership` 引文改为第9条知识产权句，不再是表格勾选行 |
| `aqsiq-equipment-supervision-2010.docx` | 7 / 2 / 1 → **4 / 3 / 3** | 适用法律第2条 → ok；`ip-ownership` 发现第17条版权归监理人 → violated；保密引文对齐第27条；争议解决指向空白《专用条件》 → violated（claim/quote 对齐） |
| `jilin-house-lease.docx` | 4 / 4 / 2 → **5 / 2 / 3** | 付款期限不再把“每逾期一日”读成 1 日 → missing；空白逾期违约金 → violated；验收引文改为交验/交付条款 |
| `jingjinji-commission-2024.docx` | 6 / 2 / 2 → **6 / 2 / 2** | 双方均可随时解除 → `unilateral-termination` ok；空白逾期违约金 → violated；争议解决未勾选模板 → violated（不再误引说明文字） |
| `jingjinji-industrial-goods-sale-2023.docx` | 6 / 3 / 1 → **6 / 2 / 2** | 空白逾期违约金比例 → violated；未勾选争议解决选项 → violated（claim 不再称“同时约定仲裁与诉讼”） |
| `jingjinji-lease-2023.docx` | 5 / 3 / 2 → **5 / 2 / 3** | 空白逾期违约金 → violated；未勾选争议解决 → violated；验收引文改为租赁物检验/默认验收句 |
| `chenglan-2000.docx` | 6 / 2 / 2 → **6 / 2 / 2** | 争议解决 claim 改为空白仲裁机构模板；其余不变 |

### 3.1 已修复的模板感知问题（对应最初外部测试）

- **空白金额/比例不再判 ok**：`late-payment-interest` 对“违约金 元”“按日租金 倍”“万分之 的违约金”“价款的 ‰”等占位句返回 `violated`（claim 明确“利率/金额为空白模板字段”）；有真实数值的 dev 合同仍为 `ok`。
- **未勾选框不算约定**：`dispute-resolution` 先剔除无勾选标记的 `□` 选项行；只剩空白选项时判 `violated`（claim 为“选项为未勾选的空白模板”），不再把 `□向 人民法院提起诉讼` 与 `□向 仲裁委员会申请仲裁` 当成“或裁或审冲突”；“第 种方式”/空白法院/空白仲裁委选择同样识别为模板未填写。
- **引文关键词对齐**：保密条款先筛 `保密|商业秘密|机密` 并优先取含“商业秘密/保密义务”的条款和句子（设备监理引文从错位的第14条改为第27条）；知识产权条款过滤纯 `□` 勾选行并支持“版权归监理人、委托人仅有权使用”表述；验收条款优先正文中的验收/交验/检验句，避开附件表格使用说明；争议解决引文包含“争议/解决方式/第 种方式/专用条件”等关键词。
- **误匹配修正**：付款期限跳过“每逾期一日…支付违约金”等违约罚则；`unilateral-termination` 识别“甲方或者乙方”“双方”“任何一方”等对等解除表述；`governing-law` 支持“适用的法律是指中华人民共和国的法律”（`的` 字间隔）并在候选词中补充“适用的法律”。

### 3.2 仍未解决 / 需要政策与 gold 决定的分歧

确定性引擎与 Agent 在以下三处仍有 verdict 分歧（修复后无 gold，不能判定谁“准确”）：

| 合同 | 规则 | 确定性 | Agent | 说明 |
| --- | --- | --- | --- | --- |
| `aqsiq-equipment-supervision-2010` | `confidentiality-term` | violated（有保密义务但无期限，引文第27条） | missing | 规则语义：有保密条款但缺期限算 violated 还是 missing，需在 Playbook/gold 明确 |
| `nds-data-development-2025` | `ip-ownership` | violated（有知识产权条款但未约定归甲方） | missing | 同上：存在相关条款但无归属安排的类型约定 |
| `jilin-house-lease` | `late-payment-interest` | violated（有逾期违约金公式但金额/倍数为空） | ok（提示签署前填实） | 空白公式是否视为“已约定计算方式”，需政策决定 |

## 4. 真实模型 Agent 测试（OpenCode Go `deepseek-v4.1-flash`）

在 3 份官方合同上跑了真实 Agent（`clauselens review ... --mode agent --save-messages`；`nds` / `aqsiq` 用 `--parser builtin`，`jilin` 用默认 `--parser auto`，验证了“Docling 单叶 → 回退 builtin（21 条）”链路，`run_meta.parser.warnings` 记录了回退原因）。三份均 10/10 规则由模型写入终态、`exitCode=0`、无 `runtime_error`、独立核验 0 未核验引文；Agent 输出不受本轮确定性规则修复影响（`body_text` 只被确定性引擎使用）：

| 合同 | 条款 | Verdict（missing / ok / violated） | 模型请求 | 工具尝试/成功 | 重试反馈 | 输入/输出 tokens | 耗时 | 未核验引文 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `nds-data-development-2025.docx` | 15 | 6 / 3 / 1 | 58 | 68 / 68 | 0 | 297,368 / 12,627 | 204.8s | 0 |
| `aqsiq-equipment-supervision-2010.docx` | 69 | 5 / 3 / 2 | 55 | 78 / 77 | 1 | 352,206 / 25,190 | 252.6s | 0 |
| `jilin-house-lease.docx`（auto→builtin） | 21 | 5 / 3 / 2 | 47 | 66 / 66 | 0 | 248,274 / 15,200 | 151.3s | 0 |

> `nds` 与 `aqsiq` 并行执行（墙钟约 4.2 分钟），`jilin` 单独执行（151.3s）；均无 Critic（默认关闭）。总计 160 次模型请求、212 次工具尝试、897,848 输入 / 53,017 输出 tokens。

- **`nds-data-development-2025`**：`confidentiality-term=ok`（第 10 条引用“无论本合同是否成立…直至相关信息经合法渠道成为公开信息”）；`ip-ownership=missing`（第9条仅不侵权义务，无归属约定）；`dispute-resolution=violated`（第十三条选项/机构空白）；`acceptance-standard=missing`、`governing-law=missing`、`payment-term-max-60d=missing`、`late-payment-interest=missing`、`liability-cap-min=missing`、`unilateral-termination=ok`、`no-full-prepayment=ok`。
- **`aqsiq-equipment-supervision-2010`**：`governing-law=ok`（第二条“本合同适用的法律是指中华人民共和国的法律、行政法规”）；`ip-ownership=violated`（第十七条“监理人对于由其编制的所有文件拥有版权，委托人仅有权为本项目使用”）；`confidentiality-term=missing`（第二十七条有保密义务、无期限，专用条件空白）；`dispute-resolution=violated`（第四十五条指向空白专用条件）；`liability-cap-min=missing`；`payment-term-max-60d=missing`、`late-payment-interest=missing`、`acceptance-standard=missing`、`unilateral-termination=ok`、`no-full-prepayment=ok`。
- **`jilin-house-lease`**：`payment-term-max-60d=missing`（第五条租金支付时间等空白）；`late-payment-interest=ok`（第十二条有按日/按租金倍数计付公式，但金额与倍数空白，claim 提示签署前填实）；`acceptance-standard=violated`（仅交验签字视为交付，无客观指标/默认验收期限）；`dispute-resolution=violated`（第十六条选择栏空白，仲裁机构未填且并列两种方式）；`confidentiality-term/ip-ownership/governing-law/liability-cap-min=missing`；`unilateral-termination=ok`、`no-full-prepayment=ok`。
- **修复后 确定性 vs Agent 一致性（无 gold，仅观察分歧）**：`nds` **9/10**、`aqsiq` **9/10**、`jilin` **9/10**（修复前分别为 8/10、6/10、9/10）；仅剩上表 3 处分歧。三合同请求 47–58 次/份（全局上限 80），单规则最长 55.7s（规则墙钟上限 90s）。
- 工件：`runs/external-nds-agent-001/`、`runs/external-aqsiq-agent-001/`、`runs/external-jilin-agent-001/`（含 `run_meta.json` / `findings.json` / `messages.json` / `spans.json` / `report.html`，`runs/` gitignore）。

## 5. 本轮修复/新增

- `document/parser.py`：中文序号顶级标题分条；`auto` 对 Docling 单叶折叠回退 builtin；`auto` 扫描 PDF 快速预检；`ClauseNode.body_text` 保留与标题同行的正文。
- `engine/reviewer.py`：模板感知 helpers（`_has_blank_amount`、`_has_blank_dispute_slot`、`_strip_unchecked_option_lines`）、各 handler 的空白/勾选/关键词引文对齐修复，以及候选词扩充（`版权`、`适用的法律`）。
- `scripts/fetch_external_contracts.py`：外部官方合同抓取脚本（pinned commit、manifest、本地忽略目录）。
- 测试：`tests/test_document.py`（+2）、`tests/test_docling_adapter.py`（+2）、`tests/test_engine.py`（+3）；全套 **132 passed, 1 skipped**；deterministic dev eval 保持 29/30、P 92.9% / R 100% / F1 96.3% 不变。
- 未改动 `evals/` 的 gold 或已发布评测数字；外部原始文件/运行结果不入库。

## 6. 待办/边界

- **没有独立 gold、没有真实已填写合同**：以上是未填写的官方模板；不能给出准确率、P/R/F1 或“Agent 更准”的结论。要得到准确率需要：① 找公开的已签署合同（如政府采购合同公告附件）或脱敏履约合同；② 由独立标注者按统一指南标注 10 条规则（建议先 3–6 份 / 30–60 项），冻结为外部 holdout 后再跑 `clauselens eval`。
- **需政策决定的语义分歧**：上表 3 处分歧（有保密义务无期限=violated/missing；有 IP 条款无归属=violated/missing；空白违约金公式=violated/ok）应在 Playbook 与 gold 约定层面统一，而不是继续堆启发式。
- **解析边界**：显式 `--parser docling` 对折叠合同仍保留单叶（`auto` 才回退）；DOCX 表格单元格文本部分丢失；扫描 PDF 无 OCR（直接拒绝，但不再慢等 Docling）。
- **Agent 样本**：3 份合同、单模型、单次运行；`aqsiq` 有 1 次 `ModelRetry`；Go 无 `genai-prices`，成本以请求/token 计。
