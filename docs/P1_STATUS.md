# P1 状态（2026-12-24 本轮）

口径：**已实现** = 代码落地且有测试/实际运行验证；**已设计未实现** = 有方案无代码；
**规划中** = 路线图。数字均为本机实测，不代表生产指标。

## 已实现（本轮）

| 项 | 内容 | 验证 |
| --- | --- | --- |
| CI | `.github/workflows/ci.yml`：backend（ruff 基线 E9+F、pytest、deterministic eval 回归）、tier2-onnx（断言 ONNX 运行时存在，缺失即红，不静默 skip）、frontend（npm ci + build） | eval 命令与 Tier2 测试本机实跑；workflow YAML 静态校验。**CI 本身尚未在 GitHub 上跑过**（未推送） |
| Tier2 依赖修复 | `stackone-defender[onnx]` 不带 `tokenizers`，Tier2 此前实际不可用；补 `tokenizers>=0.20,<0.23`（1.0 移除了 `enable_truncation`） | Tier2 语义检测测试本机端到端通过（真实 ONNX 模型加载+打分，此前 skip；2 skipped 均为 Docling 可选集成） |
| Docker | 多阶段 `Dockerfile`（node 构建前端 + python:3.12-slim、非 root、healthcheck、data 卷）+ `docker-compose.yml`（默认只绑 127.0.0.1）+ `.dockerignore`；CI 含 docker build + compose config + health 冒烟 job | **本机无 Docker，仅静态校验，未实跑构建；待推送后由 CI 验证** |
| 认证限流 | login / login-code / send-code / forgot 每 IP+账号滑动窗口，SQLite 持久化（只存 key 哈希），429 + `Retry-After`，登录成功清零；环境变量可调/关闭 | `tests/test_p1_governance.py` |
| 工具治理最小层 | `runtime/tool_policy.py`：5 工具注册表（风险/读写分类、唯一写工具 record_finding）、调用前策略拦截（未注册/需审批工具 fail-closed 拒绝）、决策审计轨迹（不记参数与合同文本）；注册表与实现不一致时启动即报错 | `tests/test_p1_governance.py` + Agent 运行时全量回归 |
| `--allow-partial` | 含扫描/图片页的 PDF 只审查可提取文本页；结果 `partial=true`、warning 明示未审页、run_meta 记录 `parser.partial/scannedPages`、退出码 3；全扫描仍拒绝；不启用 OCR | `tests/test_p1_governance.py`（解析器 + CLI） |
| 文档同步 | README 断链（已删 `DESIGN.v0.4.1.md` → `设计规划书.md`）、测试数更新、本页三态清单 | 人工核对 |

测试：基线 157 passed / 3 skipped → **168 passed / 2 skipped**
（新增 10 项 P1 测试；Tier2 测试由 skip 转为实跑通过；2 skipped 为 Docling 可选集成）。
前端 `npm run build` 通过。ruff 基线（E9+F）干净；ruff 默认规则下仍有 200+ 风格类
findings（多为 FastAPI `Depends` B008、宽泛 except），扩大规则集是后续 ratchet，不在本轮。

## 已设计未实现 / 部分

- **工具治理**：只有进程内最小层；审计轨迹在内存 deps 中（非与业务写同事务的持久审计），需审批工具无放行通道、直接拒绝。MCP/外部工具注册、按租户授权、人工审批通道、
  幂等键、超时/重试/熔断均未实现——当前没有外部工具可治理，先做是空转。
- **可观测/运维**：已有 OTel 本地 spans；集中日志/指标/告警、成本统计
  （OpenCode Go 无定价接入，`estimated_cost_usd=0` 不代表免费）未实现。
- **解析/报告**：表格跨页保真、页图 bbox 高亮未实现（bbox 数据已在解析层保留）。
- **评测扩展**：CUAD span 抽取层、多模型稳定性 pass^k 未实现；
  silver holdout 本人标注未完成，正式评测未运行（见 `evals/README.md`）。
- **旧 sha256 密码迁移期限**：登录成功自动升级已实现；强制失效期限未定，
  需产品决策（演示账号与存量用户影响），不在本轮擅自定。
- **真实短信/邮件验证码通道**：未接，send-code 对非演示账号不发码（防枚举通用响应）。

## 规划中（P2，非目标不变）

多租户 SaaS、SSO、计费、电子签署；OCR、英文合同/CUAD 全 41 类、长期记忆、知识库 RAG；
SQLite → Postgres/任务队列（单机 SQLite 是当前明确取舍，限流已落 SQLite 可跨进程）。

## 已知边界

- 限流不信任 `X-Forwarded-For`（无 trusted-proxy 配置）：反向代理后所有客户端
  共享代理 IP 桶（仍按账号区分）。上代理前需补 trusted-proxy 配置。
- demo 认证默认开是已确认决定（仅绑定种子演示账号）；非演示部署设
  `CLAUSELENS_DEMO_AUTH=0`，compose 已透传该变量。
- `--allow-partial` 的缺失类结论可能不成立，退出码 3 与 partial 标记就是为此；
  不得把 partial 结果计入评测通过或完整审查结论。
