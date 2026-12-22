# 网上公开合同数据集测试（CUAD / CCL-DRR / CRRBench）

这轮从网上找了三个公开数据集，下载到 `data/external/`（`data/` 已 gitignore，**全量外部数据未提交**），用本项目的解析器、FTS5+jieba 检索与标签校验跑了一轮**组件级**测试。后续工作台种子数据只从 CCL-DRR 中选取了 84 条条款（7 类 × 12 条，MIT 署名保留在 `samples/ccl-drr/`，见 [`CCL_DRR_SEED_DATA.md`](./CCL_DRR_SEED_DATA.md)）；CUAD/CRRBench 原文仍未入库。

它们**不是**本项目 10 条规则的直接 gold：CUAD/CRRBench 是英文合同与英文审查点，CCL-DRR 是中文 clause 级法条/风险数据；所以下面能给的是解析/检索/数据完整性指标，**不能当作本项目的规则准确率**。

## 1. 数据来源与许可

| 数据集 | 内容 | 许可 | 大小 | 本地位置 | 抓取 |
| --- | --- | --- | --- | --- | --- |
| **CUAD v1** (`theatticusproject/cuad`) | 510 份真实 SEC 英文合同（上下文合计 26,807,133 字符），41 个条款类别，20,910 个 QA（6,702 个正例 QA、13,823 个正例答案 span） | **CC-BY-4.0** | `CUAD_v1.json` 40,128,638 B（sha256 `ed0b77d8…`）+ 3 个 PDF | `data/external/cuad/` | `hf-mirror.com`（官方 HF 镜像；`huggingface.co` 直连超时） |
| **CCL-DRR** (`im1129/CCL-DRR`) | 中文 clause-法条-双角色风险数据集：train 6,794 / dev 976 / test 1,946（共 9,716 条），4,327 条候选法条，7 类合同，3 档 clause 标签 + 双角色风险 | **MIT** | repo zip 5,192,110 B（sha256 `a5ec0734…`） | `data/external/ccl-drr/` | GitHub codeload |
| **CRRBench** (`TimeOverflow/CRRBench`) | 40 份英文 Markdown 合同（8 类业务 × 5），20 个审查点，800 个合同级二元标签（130 正 / 670 负） | 仓库代码 **MIT**；README 声明数据集仅用于**学术研究** | repo zip 176,513 B | `data/external/crrbench/` | GitHub codeload |

- 复现抓取：`python scripts/fetch_online_datasets.py`（`--datasets cuad ccl-drr crrbench`，`--force` 可重下）；每个目录写 `manifest.json`（URL、许可证、字节数、SHA-256）。
- 也曾查看 `danish-legalyze/contract-risk-review-v03`、`beatsprom/legal-contract-review-sft-dpo-2026`、`senrylee/chinese-contract-legal-qa`、`Mr-Dintov/Legal-Contract-Clause-Risk-Corpus` 等：前者为合成数据/非合同全文/问答或样本，未作为本轮主测试集。
- 复现测试：`python scripts/online_dataset_benchmark.py`（约 3 分钟；输出 `data/external/benchmark_results.{json,txt}`，不入库）。

## 2. CCL-DRR：用项目同款 FTS5 + jieba 做「法条检索」测试（有 gold）

- 任务：给定 test 集的 1,946 条合同 clause 查询（`test_query.json`），从 4,327 条候选法条中检索其 `law_reference`（gold 法条）；按 `《法律名》第X条` 对齐到候选 id，**1,946/1,946 全部可对齐**。
- 实现：与 `runtime/agent.py::FTS5ClauseIndex` 相同的 SQLite FTS5 + jieba `lcut_for_search` 分词（小写、去重、取前 16 token、OR、BM25 排序），索引 title+body；**无向量检索、无重排**。
- 结果（test 1,946 条；基准脚本总耗时 22.1s，其中建索引 4.0s、1,946 次查询 18.1s）：

| 指标 | 数值 |
| --- | --- |
| Recall@1 | 292 / 1,946 = **15.0%** |
| Recall@5 | 538 / 1,946 = **27.7%** |
| Recall@10 | 658 / 1,946 = **33.8%** |
| MRR@10 | **0.2056** |

按合同类型（R@1 / R@5 / R@10）：

| 合同类型 | n | R@1 | R@5 | R@10 |
| --- | --- | --- | --- | --- |
| 租赁/房地产 | 170 | 30.6% | 48.8% | 55.9% |
| 劳动/用工 | 489 | 22.7% | 39.3% | 48.3% |
| 买卖/交易 | 178 | 15.2% | 32.0% | 38.8% |
| 金融/借贷 | 375 | 8.5% | 20.3% | 24.3% |
| 技术/知识产权 | 168 | 11.3% | 17.9% | 23.8% |
| 保险/保理 | 321 | 9.7% | 19.6% | 23.7% |
| 服务/顾问 | 245 | 8.2% | 15.1% | 20.8% |

- **解读**：这是纯词法 BM25 在 4,327 条高度相似法条上的结果，R@10 33.8% 说明「合同 clause → 具体法条」单靠 FTS5 远不够；若要把「法律依据」做成产品能力，需要语义向量召回 + 精排/LLM 重排（或改用更强中文 encoder），并分合同类型校准。
- **限制**：CCL-DRR 是 clause 级生成文本（README 自述 clause-article pairs），不是完整合同；该测试只衡量项目检索组件，不衡量本项目 10 条审查规则，也不是 CCL-DRR 论文的官方 baseline。

## 3. CUAD：510 份真实 SEC 合同的解析、gold span 粒度与检索测试

### 3.1 解析器鲁棒性（builtin）

- **510/510 全部解析成功且 `check_coverage()` 通过**（0 failure）；基准脚本总解析耗时 13.9s（平均约 27ms/合同，纯文本输入）。
- 上下文是 flattened 文本：换行数 min/median/max = 0 / 203 / 6,297，其中 6 份为 0 换行；builtin 解析出的 leaf 数 min/median/mean/max = **1 / 72.5 / 145.97 / 2,016**；6/510 份为单 leaf。
- **1.0 的 leaf 都是 `s-auto-*`（非 auto 识别 0 条）**：builtin 尚未识别英文 `ARTICLE` / `Section` / `1.1` 标题；当前仅靠换行切段。最长 leaf 字符数中位数 2,374。
- **CUAD 专家 gold 答案 span 的条款粒度**（13,823 个正例 answer span）：
  - 能完整落在**单个** parsed leaf 内：**9,344 / 13,823 = 67.6%**（另 32.4% 跨 leaf，无法给出单条证据引文）；
  - 且所在 leaf ≤ 2000 字符：**5,328 = 38.5%**；所在 leaf 长度中位数 1,485 字符。
  - 说明：leaf 现在是「按换行切的段」而非真正条款，67.6% 的包含率对证据引用可用度仍不够；要提升需要英文标题识别（`ARTICLE` / `Section` / 编号标题）或更好的 PDF 版面解析。

### 3.2 真实 CUAD PDF 解析（3 份小 PDF）

下载了 3 份真实 CUAD PDF 到 `data/external/cuad/pdfs/`（均 29–43KB）：

| PDF | builtin | Docling |
| --- | --- | --- |
| `web-hosting-1997.pdf`（1 页） | 1,445 字符 / 10 leaves / 毫秒级 | 1,431 字符 / **1 leaf** / 64.0s（首次加载模型） |
| `cooperation-2014.pdf`（1 页） | 2,791 字符 / 1 leaf / 毫秒级 | 2,789 字符 / 1 leaf / 2.6s |
| `endorsement-2000.pdf`（2 页） | 6,293 字符 / 33 leaves / 毫秒级 | 6,246 字符 / **2 leaves** / 5.8s |

- 对英文真实 PDF，Docling 往往把整份合同并成 1–2 个大 leaf；builtin 按行切出更多段，但又没有英文标题层级。`auto` 的「Docling 单叶 → 回退 builtin」只在原本就是单叶而 builtin >1 时触发，能救 `web-hosting-1997`（docling 1 → builtin 10），但 `endorsement-2000`（docling 2）不会回退；英文合同的真实条款切分需要专门处理。

### 3.3 用项目 `FTS5ClauseIndex` 在 CUAD 上做证据 span 检索

- 对 510 份合同逐份用项目真实 `FTS5ClauseIndex` 建索引；对每个正例 QA，只用「gold 答案 span 能落在单个 leaf 内」的 **5,117 / 6,702** 个 QA 评估（另 1,585 个因 span 跨 leaf 无法评）；检索 top-5 leaf，命中任一含 gold span 的 leaf 即算命中。
- 结果：

| 查询 | R@1 | R@5 | MRR@5 |
| --- | --- | --- | --- |
| CUAD 完整 question 文本 | 690 / 5,117 = **13.5%** | 1,980 = **38.7%** | 0.224 |
| 仅类别名（如 `Governing Law`） | 932 = **18.2%** | 2,194 = **42.9%** | 0.273 |

- 部分类别（question 查询 R@1 / R@5）：`Governing Law` 28.3% / 56.3%、`License Grant` 20.2% / 47.3%、`Cap On Liability` 18.5% / 45.1%、`Anti-Assignment` 18.3% / 48.6%；而 `Parties` 6.1% / 22.0%、`Document Name` 5.4% / 20.5%、`Agreement Date` 5.2% / 24.1%（这些字段往往不在单行正文里或格式零散）。
- **限制**：这是英文文本 + 中文 jieba/FTS5 词法检索 + 段落级 leaf 的组件测试；不是 CUAD 官方任务分数，也不是本项目规则准确率。

## 4. CRRBench：标签完整性校验 + 40 份合同解析

- 数据校验：`risk_labels.csv` 40 行 × 28 列（8 元数据 + 20 标签），20 个审查点，标签 **130 正 / 670 负 = 800**，每个审查点至少 1 个正例；`Risk Count`、`Matched Review Points`、文件路径全部一致，自检 `valid=True`、0 error；仓库自带 `validate_dataset.py` 通过，数据集指纹 `7c8b78b0a0441f8d1477d680a35e126c9a387c5888e5488b33352b7c97fd2b15` 与其 README 一致。
- 解析：40/40 Markdown 合同均解析成功且覆盖不变量通过，<1s；leaf 数 min/median/mean/max = 9 / 53 / 53.6 / 141；**auto leaf 占比 1.0**（英文 Markdown 标题 `# Contract` 被 `_extract_text` 去掉，`1. Price and Tax` 这类编号标题未识别，按段落成 leaf）。
- **为什么没有在本轮用 CRRBench 打分**：20 个审查点里只有 **Confidentiality（5 正）、Governing law（4 正）、Dispute resolution（14 正）** 与本项目 10 条规则概念上重叠，但定义、受保护方视角、标签粒度（合同级二元 vs 本项目三分类 + 证据）均不同；其余 17 个审查点（Typographical errors、Clause numbering、Cross-references、Bank account numbers 等）不在当前 Playbook。直接套用会把“不同任务”误当准确率，因此本轮只报告数据完整性和解析结果。

## 5. 结论与下一步

1. **可复用的真实数据资产已就位**：CUAD（真实英文合同 + 专家 span，CC-BY-4.0）、CCL-DRR（中文 clause-法条风险，MIT）、CRRBench（40 合同 × 20 审查点二元标签，学术用途）。脚本可一键下载并复现本轮全部指标；全量数据不入库，工作台种子仅提交 CCL-DRR 的 84 条选定条款及派生拼接合同（见 [`CCL_DRR_SEED_DATA.md`](./CCL_DRR_SEED_DATA.md)）。
2. **能得到的量化结论（组件级）**：
   - 解析：CUAD 510/510、CRRBench 40/40 coverage 通过；但英文标题识别为 0（auto share 1.0），CUAD gold span 单 leaf 包含率 67.6%（≤2000 字符 leaf 仅 38.5%）。
   - 检索：项目同款 FTS5+jieba 在 CCL-DRR 法条检索 R@10 = 33.8%、MRR = 0.206；在 CUAD 证据 span 检索 R@5 = 38.7%（question）/ 42.9%（类别名）。词法召回是瓶颈，下一步应做 embedding + rerank，而不是继续加关键词。
   - 标签：CRRBench 标签完整性通过（800/800，指纹一致），但其标签与本项目 Playbook 不同轴，不能直接当本项目 gold。
3. **仍不能给本项目 10 条规则的准确率**：CUAD/CCL-DRR/CRRBench 都没有按本项目「10 条规则 × 三分类 + 证据不变量」独立标注；要做准确率仍需：① 用之前统一的判定口径，请独立标注者给 30–60 个 `(合同, 规则)` 标 `ok/violated/missing` 与证据；或 ② 将 CRRBench 的 3 个重叠审查点做正式映射/裁决，但需解决定义与受保护方视角差异。本轮不伪造这一数字。
4. **可选工程改进（由数据直接驱动）**：builtin 支持英文 `ARTICLE/Section/1.1` 标题与 Markdown 标题层级；为法条/证据检索引入向量模型 + 重排；PDF 英文合同优先检测 Docling 是否退化为单叶/两叶并回退 builtin。
