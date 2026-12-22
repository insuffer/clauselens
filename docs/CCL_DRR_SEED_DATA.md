# 工作台测试数据：CCL-DRR 条款拼接合同（7 份）

工作台原来的 9 份合成演示合同（`ct_0318` 等静态策展风险）已移除，初始数据库现在由 **CCL-DRR** 中文条款拼装出的 7 份测试合同及其**确定性引擎实测结果**构成。原始条款、抓取/拼装来源、许可与生成脚本都在仓库里，`data/hengqi.db` 可由 `Store` 自动初始化或从旧演示库迁移。

> 一句话边界：这是 **7 份条款级拼接的测试样本**，不是真实完整合同，也不是 CCL-DRR 的准确率评测；所有风险/建议均来自本项目 10 条规则引擎在该拼接文本上的实际输出，**不把 CCL-DRR 的条款标签当作引擎 gold，也不能据此声称规则准确率**。

## 1. 数据来源与许可

| 项目 | 内容 |
| --- | --- |
| 数据集 | CCL-DRR: A Chinese Contract Clause-Legal Article Dataset for Dual-Role Risk Review（NLPCC 2026） |
| 仓库 | <https://github.com/im1129/CCL-DRR> |
| 许可 | **MIT**（`samples/ccl-drr/LICENSE`，`Copyright (c) 2026 im1129`） |
| 上游规模 | 9,716 条 clause–article 对（train 6,794 / dev 976 / test 1,946），4,327 条候选法条，7 类合同，3 档条款标签 + 甲乙双角色风险分析 |
| 本次入库子集 | 7 类合同 × 12 条 = **84 条**（标签各 4 高 / 4 模糊 / 4 清晰）；完整上游文件仍在 `data/external/ccl-drr/`（gitignored） |
| 上游归档 sha256 | `a5ec07344928b83dd0efa0dc92c93c312a3ea3886fc6e8896424de812c684a07` |
| 引用 | Xiaorui Li, Siwen Zhao, Zhe Chen, Feng Qiao, Hailong Chen, Ziheng Zhu, and Yujun Li. *CCL-DRR: A Chinese Contract Clause-Legal Article Dataset for Dual-Role Risk Review*. NLPCC 2026. |

CCL-DRR README 自述其条款文本是**生成（generated）**的 clause–article pairs；它提供条款级法条/风险标注，而不是已签署的真实合同全文。我们保留这一定位，不把拼接结果包装成真实合同。

## 2. 入库文件

| 路径 | 说明 |
| --- | --- |
| `samples/ccl-drr/source_clauses.json` | 84 条选中条款的完整上游字段（`contract_clause` / `law_reference` / `label` / `variation_id` / `contract_type` / `analysis` / `overall_score` / `summary` / 来源 `split`）+ 7 份合同的拼装元数据（id/code/标题/条款顺序/人工标题） |
| `samples/ccl-drr/contracts/ccl-drr-0*-*.txt` | 7 份合同级测试文本（CCL-DRR 条款正文逐字保留；新增条款标题、合同编号/甲乙方/签署日期与「测试样本说明」声明） |
| `samples/ccl-drr/LICENSE` | 上游 MIT 许可证原文 |
| `samples/ccl-drr/README.md` | 子集说明、引文与重建命令 |
| `scripts/build_ccl_drr_seed.py` | 可复现构建脚本：渲染合同文本 → 内置解析器 → 确定性引擎 10 条规则 → 生成 `seed_ccl_drr.py` |
| `src/clauselens/seed_ccl_drr.py` | 生成的种子数据（7 份合同、findings/risks/suggestions、7 个任务、7 份报告、4 条通知、看板统计/趋势） |
| `src/clauselens/seed_data.py` | 保留工作空间/演示账号/模板/默认设置，读取生成的种子合同原文并引用 `seed_ccl_drr` |
| `tests/test_seed_ccl_drr.py` | 子集许可/标签平衡校验、种子与引擎逐条一致性复算、旧演示库迁移测试 |

`web/public/sample-contract.txt` 也已替换为 `ccl-drr-01-tech.txt`，登录页/示例合同弹窗/应用壳层配额回退值同步更新。

## 3. 选择与拼装规则

- **每个 CCL-DRR 合同类型一份**，覆盖 7 类：技术/知识产权、劳动/用工、买卖/交易、租赁/房地产、服务/顾问、金融/借贷、保险/保理。
- 每份 12 条、标签平衡（4 `风险高` / 4 `模糊不清` / 4 `清晰明确无风险`），来源包含 train/dev/test；按主题覆盖付款、交付/验收、解除、责任、保密/知识产权、争议解决/适用法律等，尽量让 10 条规则有可检索对象。
- 这是**策展子集**而非随机抽样：只用于工作台展示/冒烟/迁移演示，不能拿这 84 条的代表性推断 CCL-DRR 全量分布。
- 条款正文未改写；条款标题（如「知识产权归属与许可」）与合同头（编号 `HQ-2026-0001`~`0007`、`甲方：星河科技有限公司`、测试相对方、签署日期）是为解析器和看板趋势补充的夹具元数据。
- 每份文本顶部有声明：`本文件由 CCL-DRR 数据集（MIT）中「…」的 12 条合同条款拼接生成，仅用于衡契合同审查工作台测试，不构成正式法律文件。`

## 4. 确定性引擎实测结果

规则清单为项目默认 `vendor-purchase-cn`（10 条规则）。每份合同 10 条 finding 全部闭合，共 **70 条**：

| 指标 | 数值 |
| --- | --- |
| 合同数 / 条款数 | 7 / 84（解析叶节点 13 = 1 个首部 + 12 条） |
| 规则 verdict | `ok` 25 / `violated` 14 / `missing` 31 |
| 风险条目（violated+missing） | **45**：高风险 18 / 中风险 21 / 低风险 6 |
| 看板“审查通过率” | **35.7%** = 25 / 70 条规则通过（口径是规则项 `ok` 占比，不是合同通过率） |
| 看板“平均审查用时” | 本地构建时实测约 6ms 量级（展示为毫秒；重建时略有波动） |
| 任务 / 报告 / 通知 | 7 个已完成任务 / 7 份报告 / 4 条通知（2 条未读） |

逐合同：

| 合同 ID | 标题 | 类型 | 风险分 | 等级 | 风险数（高/中/低） | 建议数 |
| --- | --- | --- | --- | --- | --- | --- |
| `ct_ccl_01`（featured） | 技术开发与知识产权合同（CCL-DRR-01） | 技术/知识产权 | 88 | high | 5（2/2/1） | 5 |
| `ct_ccl_02` | 劳动合同（CCL-DRR-02） | 劳动/用工 | 79 | high | 7（3/4/0） | 7 |
| `ct_ccl_03` | 买卖合同（CCL-DRR-03） | 买卖/交易 | 82 | high | 6（3/2/1） | 6 |
| `ct_ccl_04` | 房屋租赁合同（CCL-DRR-04） | 租赁/房地产 | 78 | high | 9（3/4/2） | 9 |
| `ct_ccl_05` | 咨询服务合同（CCL-DRR-05） | 服务/顾问 | 84 | high | 8（2/4/2） | 8 |
| `ct_ccl_06` | 借款合同（CCL-DRR-06） | 金融/借贷 | 80 | high | 6（3/3/0） | 6 |
| `ct_ccl_07` | 保险与保理合同（CCL-DRR-07） | 保险/保理 | 88 | high | 4（2/2/0） | 4 |

逐规则（7 份合同合计）：

| 规则 | ok | violated | missing |
| --- | ---: | ---: | ---: |
| `payment-term-max-60d` | 3 | 0 | 4 |
| `no-full-prepayment` | 6 | 1 | 0 |
| `late-payment-interest` | 2 | 0 | 5 |
| `unilateral-termination` | 2 | 5 | 0 |
| `liability-cap-min` | 1 | 0 | 6 |
| `confidentiality-term` | 2 | 4 | 1 |
| `ip-ownership` | 0 | 2 | 5 |
| `acceptance-standard` | 1 | 2 | 4 |
| `dispute-resolution` | 5 | 0 | 2 |
| `governing-law` | 3 | 0 | 4 |

**如何解读这些数字（重要）**：

- 7 份合同全为 `high`，主要是默认清单面向采购/技术服务，对劳动、借贷、租赁、保险等合同同样检查付款期限、知识产权归属、违约金上限等；大量 `missing`（31/70）是**规则适用范围不匹配**导致的缺省提示，不是这些合同真的都有 6~9 项法律风险。
- 例如劳动合同的 `ip-ownership` 判 `missing`、租赁合同没有保密条款也报 `missing`，都属于清单边界；反过来，CCL-DRR 原始标签（4 高/4 模糊/4 清晰）**没有**被用作本引擎的判定结果，二者不一致本身就是有价值的测试信号。
- 合同金额/期限在种子中显示“未约定”（条款拼接不构成完整合同元数据）；看板趋势的 6 个月时间线（7~12 月）是测试夹具日期，用于让图表可渲染，不代表真实审查月份。
- 因此本页只用于工作台演示、数据迁移和回归测试；**不能**据此计算本项目 10 条规则的准确率，也不能据此评价 CCL-DRR 的官方基线。

## 5. 复现与迁移

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe scripts\build_ccl_drr_seed.py           # 重写 7 份合同文本 + seed_ccl_drr.py
.venv\Scripts\python.exe scripts\build_ccl_drr_seed.py --check   # 校验文本/种子与源码同步（耗时字段除外）
.venv\Scripts\python.exe -m pytest tests/test_seed_ccl_drr.py -q
```

- 种子版本常量：`SEED_VERSION = "ccl-drr-7x12-v2"`（v1 → v2 因引擎补齐“付款期限带主语/月份”“空白利息公式”“条件式解除”“知识产权归属信号”等模板感知后，种子风险统计从 47/20/32.9% 更新为 45/18/35.7%）。
- 旧库迁移：`Store` 启动时比较 `meta.seed_version`；不一致时只删除 `is_dynamic = 0` 的旧种子合同及其风险/建议/任务/报告，清空并重写 analytics/trend/notifications，重新写入 7 份 CCL-DRR 合同与任务/报告；**保留用户上传/粘贴的动态合同及其风险/任务/报告**（`tests/test_seed_ccl_drr.py` 覆盖）。
- 全新环境（删除 `data/` 或更换 `CLAUSELENS_DATA_DIR`）启动即自动写入新的种子数据。
- 生成的 `seed_ccl_drr.py` 中 `elapsedMs` 与 `ANALYTICS.avgReviewTime` 为构建机本地实测，重建时可有毫秒级差异；`--check` 会忽略这两个耗时字段，其余数据要求字节级同源。

## 6. 局限与后续

1. **不是完整真实合同**：7 份文本由条款拼接而来，条款之间可能缺少上下文/附件；已用可见声明和 `source` 字段标注。
2. **不是规则 gold**：CCL-DRR 的 `label`/`analysis` 保留在 `source_clauses.json`，但当前工作台没有把条款级标签映射为 10 条规则的 `ok/violated/missing` 标签；需要独立人工标注或正式映射才能评估准确率。本轮扩大外部合同集后，确定性引擎还修复了 5 类模板感知问题（见 `docs/AGENT_MORE_CONTRACTS_TEST.md`），因此 v2 种子数字与 v1 不同。
3. **默认清单的适用域外**：如果后续要把劳动/借贷/租赁/保险等类型纳入正式产品，应为每类合同配置独立 playbook；当前数据恰好暴露了这一点。
4. **仅为工作台冒烟**：真实模型/Agent 运行时未对全部 7 份 CCL-DRR 拼接合同重新跑批（此前 Agent 真实运行仍是 `samples/` 下的合成示例）；如需评估 Agent 在 CCL-DRR 拼接样本上的稳定性，应另行做 `pass^k` 与人工复核。
