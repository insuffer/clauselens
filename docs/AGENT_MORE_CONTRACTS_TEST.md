# 扩大外部合同集：新增 23 份官方合同与 12 份真实 Agent 实测

针对“测试用例太少”的问题，在原有 9 份 SAMR 官方示范文本之外，本轮又抓取了 **23 份**新的中文官方合同示范文本：先用内置解析器 + 确定性引擎全量预检，再用本项目真实 Pydantic AI Agent（OpenCode Go `deepseek-v4.1-flash`）对其中 **12 份**做完整审查，并修复了外部合同暴露的 5 类确定性模板感知问题。

> 边界不变：这些是官方发布的未填写示范文本（部分含表格/勾选栏），**不是已签署真实合同，也没有独立人工 gold**。本轮报告的是解析/Agent 运行稳定性、与确定性引擎的逐规则分歧和成本，不是法律准确率。

## 1. 新增数据来源与许可

- **来源**：国家市场监督管理总局合同示范文本库的 GitHub 镜像 [`xyaini/samr-contract-templates`](https://github.com/xyaini/samr-contract-templates)，pinned commit `7d2bc7fd8668daa7387b3871ab5fe9062f45f1c5`（与上一轮相同来源、不同文件批次）。
- **规模**：镜像共 1208 个 blob（222 DOCX / 601 PDF / 355 DOC / 24 WPS）；本轮挑选 **23 份 DOCX**（共 2,238,945 B），覆盖数据服务（2025 新合同）、委托/中介/保管、买卖、租赁、建设工程设计/监理/造价咨询、加工/定作/仓储、广告发布、校外培训、养老、物业、电商平台、驾驶培训、快递、家庭装修等类型。
- **许可与保存**：镜像仓库未声明额外许可证；文本为官方发布的合同示范文本。仅保存在本地忽略目录 `data/external/samr-more/`（`data/` 已 gitignore），不提交到仓库；`data/external/samr-more/manifest.json` 记录源路径、字节数、SHA-256 与 pinned commit。
- **复现抓取**：`python scripts/fetch_more_contracts.py`（`--force` 可重下；GitHub API contents 下载，raw.githubusercontent 在当前网络会断连）。

### 新增 23 份合同与修复后确定性预检（解析器 builtin）

| 文件 | 上游标题 | 解析叶节点 / 字符 | 确定性 ok/violated/missing | 风险分/等级 |
| --- | --- | --- | --- | --- |
| `aic-ad-publishing-1992.docx` | 广告发布业务合同（国家工商总局1992版） | 7 / 932 | 2/1/7 | 80 / high |
| `aic-factory-order-2000.docx` | 定作合同（国家工商总局2000版） | 17 / 913 | 2/2/6 | 80 / high |
| `aic-processing-2000.docx` | 加工合同（国家工商总局2000版） | 15 / 920 | 2/2/6 | 80 / high |
| `aic-warehousing-2000.docx` | 仓储合同（国家工商总局2000版） | 15 / 760 | 2/1/7 | 80 / high |
| `beijing-driving-training-2024.docx` | 北京市机动车驾驶培训服务合同（北京市2024版） | 13 / 4156 | 2/1/7 | 80 / high |
| `jjj-chenglan-2024.docx` | 京津冀地区承揽合同（京津冀2024版） | 18 / 3493 | 1/5/4 | 78 / high |
| `mca-elderly-care-2016.docx` | 养老机构服务合同（民政部、国家工商总局2016版） | 25 / 10883 | 3/2/5 | 86 / high |
| `mohurd-construction-design-2015.docx` | 建设工程设计合同（房屋建筑工程）（住房城乡建设部、国家工商总局2015版） | 22 / 25404 | 3/5/2 | 81 / high |
| `mohurd-construction-supervision-2012.docx` | 建设工程监理合同（住房城乡建设部、国家工商总局2012版） | 9 / 9286 | 3/4/3 | 81 / high |
| `mohurd-cost-consulting-2015.docx` | 建设工程造价咨询合同（住房城乡建设部、国家工商总局2015版） | 18 / 10254 | 4/3/3 | 82 / high |
| `mohurd-home-decoration-2000.docx` | 家庭居室装饰装修工程施工合同（建设部、国家工商总局2000版） | 17 / 5742 | 2/3/5 | 80 / high |
| `nds-data-broker-service-2025.docx` | 数据中介服务合同（国家数据局、市场监管总局2025版） | 12 / 4712 | 3/1/6 | 81 / high |
| `nds-data-processing-2025.docx` | 数据委托处理服务合同（国家数据局、市场监管总局2025版） | 19 / 6611 | 3/2/5 | 81 / high |
| `nds-data-provider-2025.docx` | 数据提供合同（国家数据局、市场监管总局2025版） | 17 / 6936 | 3/2/5 | 81 / high |
| `post-express-service-2008.docx` | 国内快递服务协议（国家邮政局、国家工商总局2008版） | 75 / 2029 | 2/0/8 | 80 / high |
| `samr-agri-product-sale-2025.docx` | 农副产品买卖合同（市场监管总局2025版） | 19 / 3216 | 3/4/3 | 80 / high |
| `samr-bailment-2025.docx` | 保管合同（市场监管总局2025版） | 18 / 3438 | 3/4/3 | 80 / high |
| `samr-commission-2025.docx` | 委托合同（市场监管总局2025版） | 18 / 3913 | 3/5/2 | 80 / high |
| `samr-education-training-2021.docx` | 中小学生校外培训服务合同（教育部、市场监管总局2021版） | 11 / 5743 | 4/1/5 | 87 / high |
| `samr-intermediary-2025.docx` | 中介合同（市场监管总局2025版） | 15 / 3027 | 3/3/4 | 80 / high |
| `samr-urban-house-lease-2025.docx` | 城镇房屋租赁合同（市场监管总局2025版） | 22 / 7491 | 3/3/4 | 80 / high |
| `shanghai-property-service-2023.docx` | 上海市物业服务合同（2023版包干制） | 37 / 19334 | 2/3/5 | 80 / high |
| `yangtze-ecommerce-platform-service.docx` | 长三角区域电商平台服务合同 | 15 / 7900 | 3/2/5 | 81 / high |

## 2. 解析、首轮预检与确定性引擎修复

- **23/23 全部使用 builtin 解析成功且覆盖不变量通过**，无 `scanned_pdf`/空文档/编码错误；叶节点 7–75（中位 17），字符 760–25,404（中位 4,712）。长合同（设计 25.4k、物业 19.3k、养老 10.9k）用于测试长上下文与工具调用预算。
- 首轮确定性引擎 23 份 × 10 条规则 = **230 条 finding**：`ok` 63 / `violated` 57 / `missing` 110；无崩溃。与 12 份 Agent 结果逐条对照后，发现 5 类**确定性模板感知缺陷**并修复（详见 §5）：修复后为 **`ok` 61 / `violated` 59 / `missing` 110 / `needs_human` 0**，无运行时错误。
- 修复后规则分布（23 份合计）：

| 规则 | ok | violated | missing |
| --- | ---: | ---: | ---: |
| `payment-term-max-60d` | 1 | 1 | 21 |
| `no-full-prepayment` | 23 | 0 | 0 |
| `late-payment-interest` | 4 | 9 | 10 |
| `unilateral-termination` | 22 | 1 | 0 |
| `liability-cap-min` | 0 | 0 | 23 |
| `confidentiality-term` | 4 | 11 | 8 |
| `ip-ownership` | 1 | 4 | 18 |
| `acceptance-standard` | 0 | 11 | 12 |
| `dispute-resolution` | 0 | 22 | 1 |
| `governing-law` | 6 | 0 | 17 |

- 依然暴露默认采购/技术服务清单的适用域问题：`liability-cap-min` 23/23 missing、`payment-term-max-60d` 21/23 missing（官方模板常把付款期限/违约金留空）、`dispute-resolution` 22/23 violated（勾选框/机构栏未填）。预检明细：`data/external/samr-more/deterministic-preflight.json`（忽略目录）。

## 3. Agent 批量测试设计

- 运行器：`scripts/run_contract_review_batch.py`（`--mode agent --parser builtin --workers 3 --timeout 900 --skip-existing`），12 份合同分别输出到 `runs/agent-more-20261222/<stem>/`（`run_meta.json`/`findings.json`/`clause_tree.json`/`messages.json`/`spans.json`/`report.html`，`runs/` gitignore）。
- 模型与预算（历史批次 `agent-more-20261222`）：`configs/models.yaml`（`openai-chat:deepseek-v4.1-flash`，`temperature=0`，`max_tokens=4096`；单规则 `maxLlmCallsPerRule=8`、`maxToolCallsPerRule=14`、`maxToolAttemptsTotal=24`、墙钟 90s/规则、总请求 80；Critic 关闭）。P0-4 起默认预算调整为 `12 / 24 / 36 / 120s / 120`，3 份失败合同复跑结果见 §7。
- 12 份 Agent 样本：3 份国家数据局 2025 数据合同 + 4 份市场监管总局 2025 合同（城镇租赁/委托/保管/农副产品买卖）+ 3 份建设工程咨询类合同（设计/监理/造价咨询）+ 2 份平台/物业合同（长三角电商平台/上海物业）。
- 时间线：Agent 批次先按原始代码跑完；随后只修复确定性引擎（不改变 Agent prompt/工具/运行时）并重跑 23 份确定性预检，再做最终对比。对比脚本：`scripts/analyze_agent_batch.py`。

## 4. Agent 实测结果

| 合同 | 条款 | Agent verdict（ok/violated/missing/needs_human） | 与确定性一致 | 模型请求 | 工具尝试 | tokens 输入/输出 | 耗时(s) | 未核验引文 | 退出码 |
| --- | ---: | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| `mohurd-construction-design-2015.docx` | 22 | 2/4/0/4 | 6/10 | 70 | 111 | 596,770 / 32,706 | 278.9 | 0 | 3（预算） |
| `mohurd-construction-supervision-2012.docx` | 9 | 4/3/3/0 | 8/10 | 65 | 87 | 496,795 / 20,620 | 229.5 | 0 | 0 |
| `mohurd-cost-consulting-2015.docx` | 18 | 4/3/2/1 | 8/10 | 65 | 86 | 487,434 / 26,656 | 279.5 | 0 | 3（预算） |
| `nds-data-broker-service-2025.docx` | 12 | 3/1/5/1 | 9/10 | 49 | 60 | 248,184 / 15,789 | 223.4 | 0 | 0 |
| `nds-data-processing-2025.docx` | 19 | 2/3/5/0 | 9/10 | 53 | 70 | 286,359 / 17,798 | 184.4 | 0 | 0 |
| `nds-data-provider-2025.docx` | 17 | 2/3/5/0 | 9/10 | 52 | 68 | 283,950 / 17,595 | 184.2 | 0 | 0 |
| `samr-agri-product-sale-2025.docx` | 19 | 3/4/3/0 | 10/10 | 47 | 56 | 212,911 / 13,192 | 139.8 | 0 | 0 |
| `samr-bailment-2025.docx` | 18 | 3/4/3/0 | 10/10 | 53 | 68 | 283,114 / 20,554 | 199.2 | 0 | 0 |
| `samr-commission-2025.docx` | 18 | 3/5/2/0 | 10/10 | 52 | 61 | 257,279 / 15,720 | 167.2 | 0 | 0 |
| `samr-urban-house-lease-2025.docx` | 22 | 3/3/4/0 | 8/10 | 50 | 66 | 294,917 / 21,849 | 218.0 | 0 | 0 |
| `shanghai-property-service-2023.docx` | 37 | 2/2/5/1 | 8/10 | 63 | 93 | 519,392 / 38,519 | 373.4 | 0 | 3（预算） |
| `yangtze-ecommerce-platform-service.docx` | 15 | 2/3/5/0 | 9/10 | 50 | 63 | 285,240 / 17,920 | 179.7 | 0 | 0 |

合计：

- **12/12 合同都产出 10 条 finding（共 120 条）**，全部 10 条规则都有终态；**9/12 退出码 0，3/12 退出码 3（预算截断）**，3 份长合同共 **6 条规则**由运行时降级为 `needs_human(budget_exhausted)`；另有 1 条（数据中介合同 `payment-term-max-60d`）是**模型主动**请求人工复核（空白工作日无法做 60 天上限比较）。因此 12 份共 **7 条 needs_human**，其余 113 条由模型给出 verdict。
- **用量**：669 次模型请求 / 889 次工具尝试（866 成功）/ 20 次重试反馈 / **4,252,345 输入 tokens + 258,918 输出 tokens**；单份 139.8–373.4s；按 3 并发墙钟约 17 分钟。
- **证据核验**：按运行工件 `docling.json.canonicalText` 独立逐条核验，12 份 × 120 findings 的**未核验引文 = 0**（含负向证据）。
- **verdict 总量（Agent，12 份 × 10）**：`ok` 33 / `violated` 38 / `missing` 42 / `needs_human` 7。
- **与修复后确定性引擎对比**：`104 / 120 = 86.7%` 一致（修复前 95/120 = 79.2%）；剩余 **16 处分歧**（7 条 needs_human + 9 条语义/清单边界），逐条见 §5。

### 预算截断明细（3 份长合同）

| 合同 | 被运行时降级规则 | 触发限制 |
| --- | --- | --- |
| 建设工程设计合同（22 叶 / 25,404 字） | `late-payment-interest`、`liability-cap-min`、`acceptance-standard`、`governing-law` | 前 3 条触达单规则 `request_limit=8`（均 8 次请求）；`governing-law` 触达 `tool_calls_limit=14`（16 次工具） |
| 建设工程造价咨询合同（18 叶 / 10,254 字） | `dispute-resolution` | 单规则 `request_limit=8`（8 次请求 / 12 次工具；争议解决在通用与专用条件均有候选） |
| 上海市物业服务合同（37 叶 / 19,334 字） | `payment-term-max-60d` | 单规则 `tool_calls_limit=14`（15 次工具 / 7 次请求） |

> 结论：长合同/多候选条款场景下，当前单规则 8 次请求与 14 次工具偏紧；运行时按设计降级为 `needs_human` 而非编造结论（exitCode=3），是正确行为，但后续应研究自适应预算/上下文压缩，或对超长合同分节检索。

## 5. 确定性修复与剩余分歧

### 5.1 由本轮暴露并修复的确定性模板感知问题

1. **空白利息/违约金公式**：`按照 的标准`、`每逾期 日` 这类只在空格处留空的公式，原 `_has_blank_amount` 只识别带 `元/%/倍` 的空白，导致 `late-payment-interest` 误判 ok；新增 `_has_blank_formula_slot` 后按统一口径判 `violated`（覆盖农副产品买卖、保管、委托等；23 份中该规则 violated 由 5 增至 9）。
2. **付款期限带主语/月份**：`施工图设计文件提交后 3 个月内，发包人向设计人支付…` 原先因“3 个月内”与“支付”之间隔着主语而漏检；新增 `num 内 … 支付` 模式，设计合同正确判 90 天 > 60 天为 violated。同时排除 `催告后 28 天内仍未支付…可解除` 这类**违约宽限期**，避免把 cure period 误当付款期限。
3. **附条件解除权**：`有下列情形之一的，甲方有权单方解除合同：（1）乙方违约…（2）经催告仍不履行…` 原被 `unilateral-termination` 误判 violated；现在仅当列举原因包含违约/催告/重大泄露等有因条件时视为有条件救济（数据中介、数据委托处理、数据提供 3 份由 violated → ok；23 份该规则 violated 由 4 降至 1）。
4. **知识产权归属信号过宽**：原逻辑只要同一条款出现 `所有`（如“所有损失”）或泛泛侵权通知就判 `ip-ownership=violated`，并引用“不侵权担保”；现改为必须命中真实权属/许可/转让语句（含 `属于`、`归…所有`、`享有/保留…知识产权` 等），并优先引用含“成果/作品/软件/开发/设计/报告”的句子。修复后数据中介、长三角平台合同正确判 `missing`，造价咨询合同引用“成果文件，其著作权属于 …”判 violated。
5. **验收默认机制**：`逾期未答复的，视为委托人认可` 原被 `deemed` 正则误当默认验收合格；收紧为必须包含“验收合格/通过验收/合格”等语义，避免把一般答复视为验收。

上述修复落在 `src/clauselens/engine/reviewer.py`，并在 `tests/test_engine.py` 增加 3 个离线测试（模板公式/条件解除/IP 信号/验收语义；带主语的月份付款期限；违约宽限期不等于付款期限）。修复后种子数据也由 v1 的 47 条风险（20 高 / 21 中 / 6 低、32.9% 规则通过）更新为 v2 的 45 条风险（18 高 / 21 中 / 6 低、35.7% 规则通过）——因为技术开发与买卖合同里原先漏检的 30 天 / 5 个工作日付款期限被正确识别（见 `docs/CCL_DRR_SEED_DATA.md`）。

### 5.2 剩余 16 处分歧（Agent vs 确定性，修复后）

**A. needs_human（7 条：6 条运行时预算 + 1 条模型主动转人工）**

| 合同 | 规则 | 确定性 | Agent | 原因 |
| --- | --- | --- | --- | --- |
| 建设工程设计 | `acceptance-standard` | violated | needs_human | 单规则 request_limit=8（预算截断） |
| 建设工程设计 | `governing-law` | missing | needs_human | 单规则 tool_calls_limit=14（预算截断） |
| 建设工程设计 | `late-payment-interest` | ok | needs_human | 单规则 request_limit=8（预算截断） |
| 建设工程设计 | `liability-cap-min` | missing | needs_human | 单规则 request_limit=8（预算截断） |
| 造价咨询 | `dispute-resolution` | violated | needs_human | 单规则 request_limit=8（预算截断） |
| 上海物业 | `payment-term-max-60d` | missing | needs_human | 单规则 tool_calls_limit=14（预算截断） |
| 数据中介 | `payment-term-max-60d` | missing | needs_human | 模型主动 `insufficient_evidence`：期限天数空白，无法做数值比较 |

**B. 真实 verdict 分歧（9 条）**

| 合同 | 规则 | 确定性 → Agent | 观察 |
| --- | --- | --- | --- |
| 建设工程监理 | `acceptance-standard` | violated → missing | 合同只有“监理人监督承包人验收”等职责表述，无服务成果验收标准；确定性仍把“验收”词命中判为不完整，Agent 判缺失，**倾向 Agent 更合理**（语义域误配） |
| 建设工程监理 | `payment-term-max-60d` | missing → ok | 付款表在 5.3 表格行（首付款签约后 7 天、尾款服务期届满 14 天），确定性未解析表格行，Agent 命中；**Agent 更合理**（表格感知缺口） |
| 造价咨询 | `acceptance-standard` | missing → violated | 专用条件“质量标准”与答复期限均留空、通用条件仅泛引标准；Agent 按统一口径“有相关条款但必备要素留空 → violated”，确定性仍 missing；**倾向 Agent 符合统一口径** |
| 数据委托处理 | `no-full-prepayment` | ok → violated | 模板保留未勾选的“一次性支付…支付全部费用”选项；Agent 将其视为风险，确定性按“未勾选不算约定”判 ok；**倾向确定性更符合统一口径**（Agent 过度解读空白选项） |
| 数据提供 | `no-full-prepayment` | ok → violated | 同上（未勾选的空白一次性支付模板选项）；**倾向确定性** |
| 城镇房屋租赁 | `acceptance-standard` | violated → missing | “甲乙双方共同验收该房屋、在交割单签名并移交钥匙，视为交付/返还完成”是交付节点，不是质量标准/默认验收；**倾向 Agent 更合理** |
| 城镇房屋租赁 | `late-payment-interest` | missing → violated | 条款“乙方未按约定时间支付租金/押金/费用，按照 的标准承担违约责任”有空白标准，Agent 按迟延付款/违约责任归入 violated，确定性因未出现“逾期/违约金/利息”关键词判 missing；**边界分歧**（规则关键词偏窄 vs Agent 语义扩展） |
| 上海物业 | `acceptance-standard` | violated → missing | 确定性引文误取附件表格里的“电梯年检/验收/安全使用许可证”段落，Agent 判没有服务成果验收标准；**倾向 Agent，确定性存在附件表格误配/引文质量问题** |
| 长三角电商平台 | `confidentiality-term` | ok → violated | 确定性把“保密义务不因合同终止而免除”当作明确期限，Agent 认为未写终止后 2–3 年/永久等存续期限；**口径边界**（“不因终止而免除”是否等于永久期限，建议在规则口径中进一步明确） |

总体：修复后剩余 9 条真实分歧中，倾向确定性 2 条（未勾选一次性支付）、倾向 Agent 4 条（表格付款期限、造价验收空白、监理验收误配、物业附件验收误配）、边界/口径未定 2 条（租赁迟延付款关键词、保密“不因终止而免除”）、交付验收语义 1 条（租赁交付节点）。**没有独立 gold，不能据此计算准确率；这些是下一轮规则/解析器改进的线索。**

## 6. 复现与边界

- 复现本轮：
  ```powershell
  $env:PYTHONPATH = "src"
  .venv\Scripts\python.exe scripts\fetch_more_contracts.py
  .venv\Scripts\python.exe scripts\run_contract_review_batch.py data\external\samr-more\mohurd-construction-design-2015.docx ... `
      --out-root runs\agent-more-20261222 --mode agent --parser builtin --workers 3 --timeout 900 --skip-existing
  .venv\Scripts\python.exe scripts\analyze_agent_batch.py --out-root runs\agent-more-20261222 `
      --deterministic data\external\samr-more\deterministic-preflight.json `
      --json-out data\external\samr-more\agent-results-summary.json --markdown
  ```
  （12 份完整路径见 `data/external/samr-more/agent-results-summary.json` 的 `contracts[].path`；`deterministic-preflight.json` 由本地预检脚本生成，未提交。）
- **边界**：官方未填写模板，不是已签署合同；无独立人工 gold；Agent 只跑单次/单模型、未做 `pass^3`；`shanghai-property-service-2023.docx` 37 叶耗时 373s 是最慢样本；长合同预算截断 6 条规则，不能把这些行当成完整审查结论；所有外部原始文件与 `runs/` 工件均未提交（`data/`、`runs/` 已 gitignore）。
- 后续：把表格行/长合同分节检索纳入解析器与 Agent 工具层；用更大预算或上下文压缩复跑 3 份长合同；补中文人工 gold 后将本批合同冻结为外部 holdout。
- **本地工作台导入**：`scripts/import_external_contracts.py` 可把这 23 份外部合同导入本地 `data/hengqi.db`（`HQ-2026-0008`~`0030`，source=`SAMR 外部测试 · Agent/确定性`），其中 12 份写入 Agent 实测 findings（预算截断/证据不足规则作为 `verdict=needs_human` 风险项显示，共 7 条），其余 11 份写入确定性结果；导入任务/报告而不产生批量通知，重复运行只替换 `SAMR 外部测试%` 合同。这是**本地演示库操作**：外部原文、上传副本、DB 与 runs 工件都不入库，克隆仓库仍只含 7 份 CCL-DRR 种子合同。

## 7. P0-4 预算调整后复跑（2026-12-24，3 份预算截断合同）

- 预算修改：`configs/models.yaml` 与 `RuleBudget` 默认值调整为 `maxLlmCallsPerRule=12`、`maxToolCallsPerRule=24`、`maxToolAttemptsTotal=36`、`maxWallTimeSecondsPerRule=120`、`maxLlmCallsTotal=120`；支持环境变量与 API 表单 `budget` JSON 按请求覆盖，超限仍降级 `needs_human(budget_exhausted)` + `exitCode=3`。
- 复跑命令：`scripts/run_contract_review_batch.py data/external/samr-more/{mohurd-construction-design-2015,mohurd-cost-consulting-2015,shanghai-property-service-2023}.docx --out-root runs/agent-p0-4-20261224 --mode agent --parser-engine builtin --workers 3 --timeout 900`；工件在本地 gitignored `runs/agent-p0-4-20261224/`，分析 JSON 在 `data/external/samr-more/agent-results-p0-4-20261224.json`。
- 同一 `deepseek-v4.1-flash` 模型、`temperature=0`、`max_tokens=4096`、builtin 解析、单次运行；3 份全部 **exitCode=0、incomplete=false、10/10 规则闭合、needs_human 0**，独立引文核验未通过 0：

| 合同 | 旧 verdict（旧预算，exit） | 新 verdict ok/violated/missing/needs_human（新预算，exit） | 旧 → 新请求 | 旧 → 新工具尝试 | 新 tokens 输入/输出 | 新耗时(s) | 单规则峰值请求 / 工具 | 与确定性一致 |
| --- | --- | --- | --- | --- | --- | ---: | --- | ---: |
| `mohurd-construction-design-2015.docx` | 2/4/0/4（3） | 3/5/2/0（0） | 70 → 86 | 111 → 125 | 941,573 / 43,177 | 455.1 | 12 / 18 | 8/10 |
| `mohurd-cost-consulting-2015.docx` | 4/3/2/1（3） | 4/4/2/0（0） | 65 → 69 | 86 → 89 | 551,137 / 27,547 | 323.9 | 11 / 15 | 9/10 |
| `shanghai-property-service-2023.docx` | 2/2/5/1（3） | 2/2/6/0（0） | 63 → 59 | 93 → 83 | 432,970 / 22,800 | 205.2 | 9 / 14 | 9/10 |

- 合计：**214 次模型请求 / 297 次工具尝试（293 成功）/ 4 次重试反馈 / 1,925,680 输入 tokens + 93,524 输出 tokens**；3 份共 30 条规则全部由模型/运行时闭合，本次 3 份 `needs_human` **6 → 0**（旧批次这 3 份的 6 条均为预算耗尽；旧 12 份批次共 7 条中的另 1 条是数据中介合同模型主动转人工，不在本次 3 份复跑范围内）；与修复后确定性引擎一致 26/30 = 86.7%，剩余 4 条均为 `acceptance-standard` / `late-payment-interest` 语义边界分歧（设计合同 2 条、造价合同 1 条、上海物业 1 条），不再含预算截断项。
- 余量边界：设计合同单规则峰值请求达到新上限 12（12/12，无余量）、工具峰值 18/24；整体耗时 455s，说明预算成功覆盖当前 3 份长合同，但更长/更复杂合同仍可能触达上限并转人工队列。Critic 仍关闭；无独立人工 gold，本结果只验证预算与人工接管闭环及稳定性，不代表法律准确率。
