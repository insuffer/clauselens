# Holdout v1 冻结记录（P0-2D silver holdout）

> 证据等级：**替代证据 / silver set**（不是独立人工 gold）。
> 冻结日期：2026-12-24；规范版本：`p0-2d-spec-v0`。
> 原始公开 DOCX 保存在本地 gitignored `data/external/p0-holdout-v1/`，不提交到仓库；本目录保存冻结记录、哈希与标注模板。

## 语料清单

### 公开示范文本（主评测组，按合同切分，每份 10 条现有规则 = 40 项）

| ID | 文件 | 标题 | 字节 | 叶节点 | 字符数 | SHA-256 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| H01 | `shandong-fitness-service-2025.docx` | 山东省体育健身服务合同（山东省2025版） | 44,582 | 13 | 6,133 | `e203914eb659eb665def1fe410ebe6d583435d8496c4fda54c556da6aeef6dbf` |
| H02 | `zhejiang-furniture-custom-2023.docx` | 浙江省家具定制合同（浙江省2023版） | 55,632 | 19 | 9,080 | `c34ec417d1a7400441a1e5b6d6c310b949f12cc6513d4b416cf4ac99532595da` |
| H03 | `beijing-arts-training-2022.docx` | 北京市营利性文化艺术类校外培训服务合同（北京市2022版） | 47,122 | 12 | 5,881 | `473f7d7445c66ac6f21837ff85c6aa3af022c2a15d4dacbd06a59a94321a5a57` |
| H04 | `tianjin-exhibition-investment.docx` | 天津市展览会招商合同 | 21,910 | 14 | 2,980 | `22934afe835f99dc95109d9495111186148a3b102809da68a96dc836b29b892f` |

来源：全国合同示范文本库的 GitHub 镜像 `xyaini/samr-contract-templates`，pinned commit `7d2bc7fd8668daa7387b3871ab5fe9062f45f1c5`；完整 URL 与 repo_path 见 `freeze_manifest.json` 与 `data/external/p0-holdout-v1/manifest.json`。4 份合同**未参与此前 30 份本地 dev/调优批次**；选择时只读取了标题/路径，未查看正文或审查结果。

### 合成埋点组（单独分组报告，不混入主指标）

| ID | 文件 | 说明 | SHA-256 |
| --- | --- | --- | --- |
| H05-EMBED | `samples/p0-1d/embedded-defects-contract.txt` | P0-1D 生成的 10 个覆盖内埋点 + 2 个未覆盖结构缺陷 | `009ed4562e86e76f992477e3d4a7d15efbd7b2d41b388c96baa46d22449c8c1e` |

## 标注构成

- 单人两遍盲标：**待用户完成**（同一人，两遍间隔 ≥2 天，第二遍不看第一遍）。
- 模型第二标注：**已完成**（`openai-chat:deepseek-v4.1-flash`，独立提示词 `p0-2d-model-annotator-v0`；最终有效运行 4 次请求 / 18,981 输入 + 11,322 输出 tokens，4/4 份结构有效，40 项齐全，24 条非空 quote 全部通过逐字校验；此前一次 H03 因 `max_tokens=4096` 截断失败后改为 8192 重跑，失败尝试未计入成功运行 usage 汇总；输出在 `data/external/p0-holdout-v1/model-annotation/`，gitignored，避免用户盲标前看到）。
- 裁决：**待用户完成**（三方不一致处由用户裁决，理由写入 `adjudication_reason`）。
- 最终称谓：**silver set（单人两遍 + 模型第二标注 + 本人裁决）**，不是独立人工 gold。

## 冻结与运行纪律

- `SHA256SUMS.txt` 固定了 4 份公开合同与合成埋点合同的哈希；改动任何合同 → 版本号 +1（v2），旧结果保留不覆盖。
- 本目录 `annotations-holdout-v1.csv` 是空白标注表（40 行 = 4 合同 × 10 规则）；用户填写 `pass1_*`、隔 ≥2 天填写 `pass2_*`、再查看模型第二标注并填写 `adjudicated_verdict/adjudication_reason`。
- **在用户完成标注和裁决前，不运行 holdout 审查评测**（不提前看系统在 H01–H04 上的结论）；`scripts/prepare_p0_holdout.py` 只做哈希/解析覆盖校验，不调用审查引擎。
- 完成后由 `scripts/evaluate_p0_silver_holdout.py` 生成首次 silver 评测报告；报告必须带 `n=40 项 / 4 份公开示范文本 + 10 个埋点缺陷（单独组）`、silver 证明等级与边界说明；不能写成“法律准确率/gold 准确率”。
- 若未来修改了任何规则/提示词并重跑 holdout，必须披露第几次运行与期间改动；规则迭代优先在 dev/埋点组进行。
