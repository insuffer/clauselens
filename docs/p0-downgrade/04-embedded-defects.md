# P0-1D 合成埋点缺陷测试报告

> 证据等级：**替代证据**（合成合同 + 人工埋点缺陷；但测试执行与结果有真实原始记录）。
> 边界：这是对“已知缺陷能否被检出”的冒烟测试，**不是真实合同漏检率/准确率**，不能外推真实已签合同分布。

## 1. 材料与可复现命令

- 合成合同：`samples/p0-1d/embedded-defects-contract.txt`（sha256 `009ed4562e86e76f992477e3d4a7d15efbd7b2d41b388c96baa46d22449c8c1e`）
- 缺陷清单：`samples/p0-1d/embedded-defects-manifest.csv`（12 条：10 条现有规则覆盖 + 2 条规则未覆盖）
- 评测脚本：`scripts/evaluate_p0_1d_defects.py`（确定性引擎，builtin 解析）
- 本地结果：`data/external/p0-1d-defect-results.json`（gitignored）

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe scripts\evaluate_p0_1d_defects.py
```

## 2. 实测结果（2026-12-24）

| 缺陷 | 类别 | 规则 ID | 预期 | 实测 | 是否检出 | 引用逐字核验 |
| --- | --- | --- | --- | --- | --- | --- |
| D01 | 付款节点脱钩（全额预付） | `no-full-prepayment` | violated | violated | 是 | 是 |
| D02 | 付款期限超限 | `payment-term-max-60d` | violated | violated | 是 | 是 |
| D03 | 迟延付款利息空白 | `late-payment-interest` | violated | violated | 是 | 是 |
| D04 | 验收标准单方化 | `acceptance-standard` | violated | violated | 是 | 是 |
| D05 | 违约金上限过低 | `liability-cap-min` | violated | violated | 是 | 是 |
| D06 | 单方无理由解除 | `unilateral-termination` | violated | violated | 是 | 是 |
| D07 | 保密期限缺失 | `confidentiality-term` | violated | violated | 是 | 是 |
| D08 | 知识产权归属不利 | `ip-ownership` | violated | violated | 是 | 是 |
| D09 | 仲裁机构不明确 | `dispute-resolution` | violated | violated | 是 | 是 |
| D10 | 适用外国法律 | `governing-law` | violated | violated | 是 | 是 |
| D11 | 金额前后矛盾 | — | 不在现有规则覆盖 | not_covered | —（明确未覆盖） | — |
| D12 | 附件缺失 | — | 不在现有规则覆盖 | not_covered | —（明确未覆盖） | — |

汇总：**现有 10 条规则覆盖的 10 个埋点缺陷检出 10/10（recall=1.0，n=10，合成埋点）；证据引用逐字核验 10/10**。2 个结构性缺陷（金额矛盾、附件缺失）明确列为现有 10 条规则未覆盖，不计入召回率分母，也不应宣称系统能处理。

## 3. 观察与局限

- 埋点条款按现有 10 条规则口径设计、且文字较显性，因此 10/10 仅说明“规则对显性标准缺陷有效”，不能说明真实长合同、隐晦表述、跨附件冲突下的表现。
- 2 条未覆盖缺陷验证了 SOP v0 中“金额一致性/附件完整性需要人工或后续规则”的边界。
- 该合同作为 `evals/holdout-v1/freeze_manifest.json` 中的 `H05-EMBED` **单独分组**，不与公开合同 silver 指标混算。
- 该测试只跑了默认**确定性引擎**（不代表 Agent 模式；Agent 真实运行证据见 P0-4 的 3 份长合同工件）。
