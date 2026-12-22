# CCL-DRR selection for the 衡契 workbench

This directory contains a **selected subset** of the CCL-DRR dataset used as the
workbench's initial test data. It is not the full dataset.

## Source and license

- Dataset: **CCL-DRR: A Chinese Contract Clause-Legal Article Dataset for Dual-Role Risk Review**
- Source: <https://github.com/im1129/CCL-DRR>
- License: **MIT** (see [`LICENSE`](./LICENSE), `Copyright (c) 2026 im1129`)
- Paper/citation: Xiaorui Li, Siwen Zhao, Zhe Chen, Feng Qiao, Hailong Chen, Ziheng Zhu, and Yujun Li.
  *CCL-DRR: A Chinese Contract Clause-Legal Article Dataset for Dual-Role Risk Review*. NLPCC 2026.
- Upstream archive used for selection: `repo.zip`, sha256
  `a5ec07344928b83dd0efa0dc92c93c312a3ea3886fc6e8896424de812c684a07`.

The full upstream files (`train.json` / `dev.json` / `test.json`, 9,716 clauses)
remain outside version control under `data/external/ccl-drr/` (gitignored).

## Files

| File | Contents |
| --- | --- |
| `source_clauses.json` | 84 selected CCL-DRR clause records (7 contract types × 12 clauses) with their original `contract_clause`, `law_reference`, `label`, `variation_id`, `contract_type`, dual-role `analysis`, `overall_score`, `summary` and source `split`, plus the assembly metadata (contract IDs/codes/titles, clause order, authored clause headings). |
| `contracts/ccl-drr-*.txt` | Seven assembled contract-level test samples rendered from the selected clauses. Clause bodies are verbatim CCL-DRR `contract_clause` text; only headings, contract header metadata and the test-sample disclaimer are added. |
| `LICENSE` | Upstream MIT license, retained verbatim. |

## How the contracts are assembled

- One contract per CCL-DRR contract type: 技术/知识产权、劳动/用工、买卖/交易、
  租赁/房地产、服务/顾问、金融/借贷、保险/保理。
- 12 clauses per contract, with a balanced clause-label mix taken from the dataset:
  4 `风险高` + 4 `模糊不清` + 4 `清晰明确无风险` (84 clauses total).
- Clauses were selected for topic coherence around payment, performance/acceptance,
  termination, liability, confidentiality, IP, dispute resolution and governing law
  where the contract type offers such clauses. This is a curated workbench subset,
  **not** a random sample and **not** an accuracy benchmark.
- Each contract text starts with a visible test-sample disclaimer:
  `本文件由 CCL-DRR 数据集（MIT）中「…」的 12 条合同条款拼接生成，仅用于衡契合同审查工作台测试，不构成正式法律文件。`
- Contract codes, party names, fixture dates and clause headings are workbench
  metadata; they are not part of the upstream dataset.

The CCL-DRR clause-level labels and dual-role analyses are preserved in
`source_clauses.json` for traceability, but the workbench's seeded risks are real
deterministic-engine outputs on the assembled contract texts. See
[`docs/CCL_DRR_SEED_DATA.md`](../../docs/CCL_DRR_SEED_DATA.md) for the seeded
findings and limitations.

## Rebuilding

From the repository root:

```powershell
.venv\Scripts\python.exe scripts\build_ccl_drr_seed.py
.venv\Scripts\python.exe scripts\build_ccl_drr_seed.py --check
```

The build script renders `contracts/*.txt`, runs the deterministic engine on each
text and writes `src/clauselens/seed_ccl_drr.py` (generated workbench fixtures).
