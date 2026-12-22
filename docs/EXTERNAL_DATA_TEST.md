# 外部官方合同数据测试（SAMR 合同示范文本，本地测试记录）

对应路线图里“找真实/公开数据测试”的一项：从公开渠道找了一组**中国官方合同示范文本**，跑解析（builtin / Docling / auto）、确定性引擎与真实模型 Agent，记录有效结果和暴露的问题。  
**这不是新的 gold 评测集，也不是法律准确性结论**：没有独立人工 gold，合同是未填写的官方模板；所有原始外部文件放在 `data/external/samr/`（`data/` 已 gitignore，未提交到本仓库），仓库只保留可复现的抓取脚本、解析器修复与本报告。

## 1. 数据来源与选择

- **选择**：先看了三条公开数据路线——CUAD（英文真实商业合同，需另行下载 `data.zip`）、CCL-DRR（中文条款-法条风险数据集，MIT，clause 级生成文本）、以及全国合同示范文本库镜像。最后选 **国家市场监督管理总局合同示范文本库**（公开官方模板）的 GitHub 镜像 [`xyaini/samr-contract-templates`](https://github.com/xyaini/samr-contract-templates)：中文、官方发布、合同类型与本项目规则相关（租赁/买卖/委托/数据开发/设备监理/承揽），且是完整合同文档而不是单条 clause。  
- **许可与保存**：镜像仓库本身未声明额外许可证，文本是官方发布的合同示范文本；仅保存在本地忽略目录 `data/external/samr/`，**不提交到仓库**。抓取脚本记录 pinned commit（`7d2bc7fd8668daa7387b3871ab5fe9062f45f1c5`）、上游路径与 SHA-256 到 `data/external/samr/manifest.json`。
- **样本（9 个文件，7 DOCX + 2 PDF）**：
  - `data/external/samr/nds-data-development-2025.docx` — 数据融合开发合同（国家数据局、市场监管总局 2025 版，第1–14条 + 8 张表，5658 字符）
  - `data/external/samr/aqsiq-equipment-supervision-2010.docx` — 设备监理合同（国家质检总局、国家工商总局 2010 版，69 条，6084 字符）
  - `data/external/samr/jingjinji-lease-2023.docx` — 京津冀地区租赁合同（2023 版，一、～十四、）
  - `data/external/samr/jingjinji-industrial-goods-sale-2023.docx` — 京津冀地区工业品买卖合同（2023 版）
  - `data/external/samr/jingjinji-commission-2024.docx` — 京津冀地区委托合同（2024 版）
  - `data/external/samr/jilin-house-lease.docx` — 吉林省房屋租赁合同（示范文本）
  - `data/external/samr/chenglan-2000.docx` — 承揽合同（国家工商总局 2000 版）
  - `data/external/samr/beijing-office-lease-2022.pdf` — 北京市商业办公房屋租赁合同（2022 版，**图片/扫描型 PDF**）
  - `data/external/samr/shanghai-online-platform-service-2013.pdf` — 上海市网络交易平台经营服务合同（2013 版，**扫描型 PDF**）
- **复现抓取**：`python scripts/fetch_external_contracts.py`（首次需要联网；`--force` 可重下）。

## 2. 解析测试：真实模板暴露的中文标题与 Docling 单叶问题

### 2.1 发现并修复的问题

1. **中文序号顶级标题（一、二、三、…）不被识别**：京津冀三份模板与吉林租赁合同用“一、租赁期限”这类顶级标题而不是“第X条”。修复前 builtin 解析把它们拆成逐段叶子（无条款粒度）：

   | 合同 | 修复前 builtin 叶子数（全 auto） | 修复后 builtin 条款数 | 修复后 auto 采用引擎 |
   | --- | --- | --- | --- |
   | `jilin-house-lease.docx` | 190 | 21 | builtin（Docling 仅 1 条 → 回退） |
   | `jingjinji-lease-2023.docx` | 84 | 15 | builtin（回退） |
   | `jingjinji-industrial-goods-sale-2023.docx` | 94 | 20 | builtin（回退） |
   | `jingjinji-commission-2024.docx` | 119 | 14 | builtin（回退） |

2. **Docling 把部分官方合同折叠成 1 个条款**：对上述 4 份合同，`--parser docling` 直接返回 1 个 leaf（整份合同一个文本块），条款粒度过粗。修复：`auto` 模式下若 Docling 只产出恰好 1 个 leaf、而 builtin 能产出 >1 个条款，则回退 builtin 并在 `warnings` 记录“Docling 仅解析出单个条款，已回退内置解析器…”；显式 `--parser docling` 保持原样（不擅自改写）。
   - 代码：`src/clauselens/document/parser.py`（`_CN_SECTION_HEADING_RE`、`_is_cn_section_heading`、`_blocks_to_clauses(..., cn_section_headings=...)`、`parse_contract_bytes` auto 回退）；原有“第X条”识别与 `一、` 正文枚举不冲突（只有全文没有第X条且至少 2 个“一、”段时才启用）。
   - 测试：`tests/test_document.py::test_builtin_parses_chinese_enumerated_section_headings_when_no_article_headings`、`tests/test_docling_adapter.py::test_auto_engine_falls_back_to_builtin_when_docling_collapses_to_single_clause`。
3. **两 PDF 被拒绝（预期行为，非解析崩溃）**：`beijing-office-lease-2022.pdf`（第 11、12 页文本密度低）与 `shanghai-online-platform-service-2013.pdf`（第 1 页）均由 `scanned_pdf` guard 拒绝，不生成假“缺失”结论。
   - 但 **auto 模式性能问题**：builtin 拒绝分别仅 **0.19s / 0.02s**；auto 先跑 Docling 再落回拒绝，Beijing PDF 耗时 **164.9s**、Shanghai PDF **14.7s**。建议下一步在 auto 里先做快速文本密度预检，扫描件直接拒绝（本轮未改，避免误伤 Docling 可读的文本型 PDF）。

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
| `beijing-office-lease-2022.pdf` | — | 拒绝 | `scanned_pdf`；auto 164.9s（builtin 0.19s） |
| `shanghai-online-platform-service-2013.pdf` | — | 拒绝 | `scanned_pdf`；auto 14.7s（builtin 0.02s） |

原始解析/确定性测试明细在 `data/external/samr/test_runs/deterministic-external.json` 与 `auto-parse.json`（均未跟踪）。

## 3. 确定性引擎测试（builtin 解析，7 份可解析 DOCX）

- **形式指标**：7 份全部产出 10 条 finding（无崩溃、无 `runtime_error`），逐条 `verify_evidence_refs` 未核验数均为 **0**；确定性 review 单份 2.4–20.6ms。证据句柄与 offset 不变量成立。
- **但内容质量暴露明显问题**（官方模板大量空格/勾选框，规则未按模板语义适配；以下是真实错误示例）：
  - `jilin-house-lease`：`payment-term-max-60d` 判 `ok`，声称“付款期限为 1 日（1 天）”，引文是“甲方逾期交付房屋，每**逾期一日**…违约金”——把逾期天数误当付款期限；`late-payment-interest` 判 `ok`，引文“违约金 **元**”金额为空；`acceptance-standard` 判 `violated`，引文是《房屋交接验收表》使用说明而非验收标准；`dispute-resolution` 判 `violated`，把未勾选的仲裁/诉讼选项当冲突。
  - `jingjinji-lease-2023`：`dispute-resolution` 判 `violated`，引文只是“□向 人民法院提起诉讼。”；`acceptance-standard` 判 `violated`，引文只有标题“4.租赁物的验收”（正文其实写了“承租人…未通知的，视为验收合格”）。
  - `jingjinji-industrial-goods-sale-2023`：`dispute-resolution` 判 `violated`，把未选定“□向 人民法院提起诉讼。”与仲裁选项同时视为约定冲突；`late-payment-interest` 判 `ok` 但引文违约金比例为空（“‰”）。
  - `jingjinji-commission-2024`：`unilateral-termination` 判 `violated`，引文是“1.甲方**或者乙方**可以随时解除合同。”（双方对等解除，却判成甲方单方）；`dispute-resolution` 引文误取“说明与提示”里的“诉讼和仲裁都是解决纠纷的重要法律途径…”；`late-payment-interest` 判 `ok`，引文“万分之 的违约金”比例为空。
  - `aqsiq-equipment-supervision-2010`：`confidentiality-term` 判 `violated`，但引文是“宜作出书面形式决定，并及时送达监理人…”（不含“保密”，是候选条款里第一句不含关键词时的 fallback）；`governing-law` 判 `missing`，实际第 2 条写了“本合同适用的法律是指中华人民共和国的法律、行政法规”（漏检）。
  - `nds-data-development-2025`：`ip-ownership` 判 `violated`，引文是一行表格单元格“甲方 | □提供原始数据 … □提供知识产权 …”，并非知识产权归属条款；`confidentiality-term` 判 `violated`，引文含空白“如 ，”，未识别“直至相关信息…成为公开信息”的持续保密约定。
- **结论**：确定性引擎在**已填写/自由文本**合同（dev 合成集）上能守住证据不变量，但面对**未填写的官方模板**时启发式会被空白/勾选框/短标题误导，既有假阳性也有假阴性。它证明管线可用，不能把这里的 verdict 当法律结论。

## 4. 真实模型 Agent 测试（OpenCode Go `deepseek-v4.1-flash`）

在 3 份官方合同上跑了真实 Agent（`clauselens review ... --mode agent --save-messages`；`nds` / `aqsiq` 用 `--parser builtin`，`jilin` 用默认 `--parser auto`，在真实 CLI 中验证了“Docling 单叶 → 回退 builtin（21 条）”链路，`run_meta.parser.warnings` 记录了回退原因）。三份均 10/10 规则由模型写入终态、`exitCode=0`、无 `runtime_error`、独立核验 0 未核验引文：

| 合同 | 条款 | Verdict（missing / ok / violated） | 模型请求 | 工具尝试/成功 | 重试反馈 | 输入/输出 tokens | 耗时 | 未核验引文 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `nds-data-development-2025.docx` | 15 | 6 / 3 / 1 | 58 | 68 / 68 | 0 | 297,368 / 12,627 | 204.8s | 0 |
| `aqsiq-equipment-supervision-2010.docx` | 69 | 5 / 3 / 2 | 55 | 78 / 77 | 1 | 352,206 / 25,190 | 252.6s | 0 |
| `jilin-house-lease.docx`（auto→builtin） | 21 | 5 / 3 / 2 | 47 | 66 / 66 | 0 | 248,274 / 15,200 | 151.3s | 0 |

> `nds` 与 `aqsiq` 并行执行（墙钟约 4.2 分钟），`jilin` 因需先验证 auto 回退单独执行（151.3s）；均无 Critic（默认关闭）。总计 160 次模型请求、212 次工具尝试、897,848 输入 / 53,017 输出 tokens。

- **`nds-data-development-2025`（数据融合开发合同）的关键结论**：
  - `confidentiality-term=ok`：引用第 10 条“无论本合同是否成立，均不得泄露或者不正当使用，直至相关信息经合法渠道成为公开信息”，把“持续至信息公开”解释为持续保密义务（与确定性引擎的 `violated` 相反，属可解释的法律判断差异）；
  - `ip-ownership=missing`：第9条仅涉不侵权与商业秘密、第4/5/6条仅涉贡献分工与数据产权，未约定定制开发成果归甲方（确定性引擎引用了无关表格行而判 `violated`）；
  - `dispute-resolution=violated`：第13条争议解决方式/机构为空白，未选定仲裁或法院；
  - `acceptance-standard=missing`：无验收标准/默认验收安排（第2条仅留空数据质量表）；`governing-law=missing`：未约定适用法律；`payment-term-max-60d=missing`、`late-payment-interest=missing`、`liability-cap-min=missing`。
- **`aqsiq-equipment-supervision-2010`（设备监理合同）的关键结论**：
  - `governing-law=ok`：第2条“本合同适用的法律是指中华人民共和国的法律、行政法规”（确定性引擎漏检为 `missing`）；
  - `ip-ownership=violated`：第17条“监理人对于由其编制的所有文件拥有版权，委托人仅有权为本项目使用”（确定性引擎漏检为 `missing`）；
  - `confidentiality-term=missing`：第27条仅有保密义务、无存续期限，且专用条件相关栏为空白（确定性引擎判 `violated` 但引文错位成无关句子）；
  - `dispute-resolution=violated`：第45条指向空白的《专用条件》，未明确仲裁机构/管辖法院；`liability-cap-min=missing`：仅有“违约金与损失赔偿金之和以监理报酬总额为限”，无以合同总额百分比计的 ≥20% 上限；`payment-term-max-60d=missing`、`late-payment-interest=missing`、`acceptance-standard=missing`、`unilateral-termination=ok`、`no-full-prepayment=ok`。
- **`jilin-house-lease`（吉林省房屋租赁合同，auto→builtin）的关键结论**：
  - `payment-term-max-60d=missing`：第五条“租金支付时间”等栏位空白，未约定具体付款期限；修正了确定性引擎把“每逾期一日”误当“1 日付款期限”的假阳性（二者在此项不一致）；
  - `late-payment-interest=ok`：第十二条约定按每逾期一日计付违约金或按日租金倍数计付，但金额/倍数空白，claim 明确提示签署前填实；
  - `acceptance-standard=violated`：仅约定双方交验签字或盖章即视为交付完成，无客观验收指标/验收期限/默认验收安排；`dispute-resolution=violated`：第十六条选择栏空白，同时并列仲裁与诉讼且仲裁机构未填；
  - `confidentiality-term=missing`、`ip-ownership=missing`、`governing-law=missing`、`liability-cap-min=missing`（租赁合同无相关约定，弃权/缺失均带负向排除）；`unilateral-termination=ok`、`no-full-prepayment=ok`。
- **确定性 vs Agent 一致性（无 gold，仅观察分歧）**：
  - `nds`：**8/10 一致**；差异 `confidentiality-term`（det violated vs agent ok）、`ip-ownership`（det violated vs agent missing）。
  - `aqsiq`：**6/10 一致**；差异 `confidentiality-term`、`dispute-resolution`、`governing-law`、`ip-ownership`。其中 `governing-law` 与 `ip-ownership` 的 Agent 结论有原文直引支撑，确定性的 `missing` 是明确漏检；`confidentiality` 的确定性引文与关键词不匹配。
  - `jilin`：**9/10 一致**；唯一差异 `payment-term-max-60d`（det `ok` 来自“每逾期一日”误读；agent `missing` 符合“租金支付时间留空”的原文）。
- **成本与预算**：三合同请求 47–58 次/份（全局上限 80），单规则最长 55.7s（规则墙钟上限 90s），所有规则在 6 次请求/14 次工具调用预算内闭合；Go 无 `genai-prices`，成本以请求/token 计。无 Critic 时无 Critic 请求。
- 工件：`runs/external-nds-agent-001/`、`runs/external-aqsiq-agent-001/`、`runs/external-jilin-agent-001/`（均含 `run_meta.json` / `findings.json` / `messages.json` / `spans.json` / `report.html`，`runs/` gitignore）。

## 5. 这轮修复/新增

- `document/parser.py`：支持无“第X条”时按“一、二、三、…”顶级标题分条；`auto` 模式对 Docling 单叶折叠回退 builtin；新增回归测试（全套 **127 passed, 1 skipped**）。
- `scripts/fetch_external_contracts.py`：外部官方合同抓取脚本（pinned commit、manifest、本地忽略目录）。
- 本报告；未改动 `evals/` 的 gold 或任何已发布评测数字；确定性引擎的模板误判**未修复**（见下）。

## 6. 待办/边界

- **无独立 gold**：不能从这些运行得出准确率/P/R；要得到真实指标需要人工给这几份模板标注（至少 10 条规则 × 2–3 份）并冻结为外部 holdout。
- **确定性引擎需要模板感知**：忽略空百分比/空金额/未勾选框；避免“每逾期一日”当付款期限；引文必须包含触发关键词（修掉 `confidentiality-term` fallback 引文错位）；表格行/标题片段不能作为实质约定引证。属于下一轮规则引擎修复，不能通过改 gold 掩盖。
- **扫描 PDF**：本版本无 OCR，直接拒绝是正确安全行为；但 auto 先跑 Docling 耗时可达 165s，应加快速预检。
- **Docling**：`--parser docling` 显式模式仍保留单叶结果（已文档化）；`auto` 回退仅在 builtin 能拆出 >1 条时触发，单条款极小文档仍保留 Docling。
- **DOCX 表格**：本轮测试显示部分表格单元格文本未完整进入 canonical text（如买卖合同的表格），影响条款抽取完整性；未修。
- Agent 只跑 3 份合同、单模型、单次、无 gold；不构成准确率/稳定性结论。
