# P1 状态（2026-12-24 第一轮 + 第二轮）

口径：**已实现** = 代码落地且有测试/实际运行验证；**已设计未实现** = 有方案无代码；
**规划中** = 路线图。数字均为本机实测，不代表生产指标。

## 已实现（本轮）

| 项 | 内容 | 验证 |
| --- | --- | --- |
| CI | `.github/workflows/ci.yml`：backend（ruff 基线 E9+F、pytest、deterministic eval 回归）、tier2-onnx（断言 ONNX 运行时存在，缺失即红，不静默 skip）、frontend（npm ci + build） | eval 命令与 Tier2 测试本机实跑；workflow YAML 静态校验。CI 已在 GitHub 实跑四 job 全绿（backend/tier2-onnx/frontend/docker，提交 215d056） |
| Tier2 依赖修复 | `stackone-defender[onnx]` 不带 `tokenizers`，Tier2 此前实际不可用；补 `tokenizers>=0.20,<0.23`（1.0 移除了 `enable_truncation`） | Tier2 语义检测测试本机端到端通过（真实 ONNX 模型加载+打分，此前 skip；2 skipped 均为 Docling 可选集成） |
| Docker | 多阶段 `Dockerfile`（node 构建前端 + python:3.12-slim、非 root、healthcheck、data 卷）+ `docker-compose.yml`（默认只绑 127.0.0.1）+ `.dockerignore`；CI 含 docker build + compose config + health 冒烟 job | CI docker job 已实跑通过（build+compose+health 冒烟）；首跑曾因非 editable 安装路径错位失败，已修复 |
| 认证限流 | login / login-code / send-code / forgot 每 IP+账号滑动窗口，SQLite 持久化（只存 key 哈希），429 + `Retry-After`，登录成功清零；环境变量可调/关闭 | `tests/test_p1_governance.py` |
| 工具治理最小层 | `runtime/tool_policy.py`：5 工具注册表（风险/读写分类、唯一写工具 record_finding）、调用前策略拦截（未注册/需审批工具 fail-closed 拒绝）、决策审计轨迹（不记参数与合同文本）；注册表与实现不一致时启动即报错 | `tests/test_p1_governance.py` + Agent 运行时全量回归 |
| `--allow-partial` | 含扫描/图片页的 PDF 只审查可提取文本页；结果 `partial=true`、warning 明示未审页、run_meta 记录 `parser.partial/scannedPages`、退出码 3；全扫描仍拒绝；不启用 OCR | `tests/test_p1_governance.py`（解析器 + CLI） |
| 文档同步 | README 断链（已删 `DESIGN.v0.4.1.md` → `设计规划书.md`）、测试数更新、本页三态清单 | 人工核对 |

测试：基线 157 passed / 3 skipped → **168 passed / 2 skipped**
（新增 10 项 P1 测试；Tier2 测试由 skip 转为实跑通过；2 skipped 为 Docling 可选集成）。
前端 `npm run build` 通过。ruff 基线（E9+F）干净；ruff 默认规则下仍有 200+ 风格类
findings（多为 FastAPI `Depends` B008、宽泛 except），扩大规则集是后续 ratchet，不在本轮。

## 第二轮已实现（2026-12-24）

| 项 | 内容 | 验证 |
| --- | --- | --- |
| CUAD span 抽取层 | `evaluation/cuad.py`：本地 CUAD_v1.json loader（`CLAUSELENS_CUAD_PATH`，数据不入库，CC BY 4.0）+ exact/overlap span P/R/F1（贪心一对一匹配、impossible 题误报计 FP）+ 按类别微平均 | `tests/test_p1_round2.py` 小 fixture；**未跑真实 CUAD 全量**，英文 span 分数不代表中文审查准确率 |
| 多模型 pass^k 统计层 | `evaluation/stability.py`：固定 k、缺失/超时计失败、pass^k/一致率/单次准确率 + 成本延迟汇总（单价未配置时金额为未知，不编造）+ Markdown 表。纯统计，不调模型 | 离线构造记录测试；真实多模型运行为手动预算步骤，未执行 |
| 表格跨页 | `document/tables.py` 保守合并：跨页重复表头（与起始表头全等+列数一致）去除并保留行页码；无表头续表/列数不一致只告警不合并 | 单元测试（重复表头/歧义两路） |
| bbox 溯源 | HTML 报告证据带 `data-page`/`data-bbox`（归一化坐标）与可见页码标签；无页图渲染，不做假高亮 | 报告 HTML 测试 |
| 可观测 | 结构化 JSON 请求日志（路由模板/状态/耗时，不记正文/凭据/query；`CLAUSELENS_STRUCTURED_LOG=0` 关闭）+ admin-only `GET /api/metrics-lite`（请求/5xx/延迟/审查数/token 累计，成本金额未知不编造） | 单元+API 测试（401/admin 两路） |
| 旧密码迁移期限机制 | `CLAUSELENS_LEGACY_PASSWORD_DEADLINE`（ISO 日期，**默认空=不启用、不锁人**）；到期后旧 sha256 账号凭正确密码登录返回 403 需重置（错误密码仍 401，不泄露账号存在性） | 单元+API 测试；具体期限待产品拍板 |
| 工具 guard 增量 | `ToolGuard`：进程内幂等键缓存（TTL）+ 熔断（阈值/半开恢复）；未接外部工具（无外部工具可治理），跨 worker 一致性不承诺 | 单元测试 |
| 验证码 sender 管线 | `runtime/code_sender.py` 可插拔接口；默认 null 行为不变；`CLAUSELENS_CODE_SENDER=log` 开发管线：生成码→哈希存储（单次使用、10 分钟过期）→sender 只记脱敏目的地、**不记录/不投递验证码明文**，非生产 | 单元+管线测试；真实短信/邮件通道仍未接 |

测试：第二轮基线 168 passed / 2 skipped → **181 passed / 2 skipped**（新增 13 项）。
ruff 基线（E9+F）干净。

## MCP 外部工具接入（2026-12-24）

| 项 | 内容 | 验证 |
| --- | --- | --- |
| MCP 客户端（治理链） | `runtime/mcp_client.py`：官方 `mcp>=2.0,<3` SDK，stdio 传输；**默认关闭**（`CLAUSELENS_MCP_ENABLED=1` 显式开启），`CLAUSELENS_MCP_COMMAND` 为 JSON argv 数组（不经 shell）可指向自己的 MCP server；子进程环境脱敏（不透传 API key）、硬超时 | `tests/test_mcp_governance.py` 真实子进程握手 list_tools/call_tool |
| 示例 MCP server | `clauselens.mcp_example_server`：只读 `lookup_enterprise` + 写操作示例 `request_enterprise_report`；数据为**本地 fixture 演示数据（结果带 `DEMO_DATA_NOT_REAL_REGISTRATION` 水印），非真实工商数据** | 握手+查询测试；真实企业数据源未接 |
| 治理链路 | 外部工具注册表 `EXTERNAL_TOOL_REGISTRY`（风险/读写分类）；未注册 fail-closed；写/高风险需审批、无审批通道默认拒绝并给原因；`ToolGuard` 幂等键+熔断；审计只记工具/决策/原因，不记参数与合同文本 | 拦截/审批拒绝/幂等计数/超时熔断测试 |
| 不可信结果处理 | 工具结果限长 + framing 包裹为不可信数据块；fixture 内置注入载荷验证假闭合标签/`<system>` 被中和 | 注入载荷测试 |
| CLI 入口 | `clauselens mcp-tools` / `clauselens mcp-lookup <企业名>`；未开启时退出码 2 并明示开启方式 | 本机实跑 |

边界：仅 stdio 本地子进程（非沙箱，仅环境脱敏+超时；只指向可信 server）；
远程 MCP 鉴权、人工审批 UI、按租户授权未实现；幂等/熔断为进程内状态。

测试：基线 181 passed / 2 skipped → **190 passed / 2 skipped**（新增 9 项 MCP 测试）。

## 已设计未实现 / 部分

- **工具治理**：进程内注册表+策略拦截+guard 原语 + MCP 外部工具治理链已落地（见上节）；按租户授权、人工审批通道、远程 MCP 鉴权未实现。
- **可观测/运维**：结构化日志+metrics-lite 已落地；集中日志/指标后端、告警、成本金额（无单价接入）未实现。Postgres/任务队列仅评估：单机 SQLite 仍是明确取舍，限流/验证码已落 SQLite 可跨进程；多实例部署或写并发成为瓶颈时再迁移，本轮不迁移。
- **解析/报告**：跨页重复表头保守合并已落地；复杂表格结构保真、页图 bbox 视觉高亮未实现（坐标数据已在报告中透出）。
- **评测扩展**：CUAD 层与 pass^k 统计层已落地；真实 CUAD 全量、多模型真实运行未执行（手动预算步骤）；silver holdout 本人标注未完成，正式评测未运行。
- **旧 sha256 密码迁移期限**：机制已落地，默认不启用；强制失效日期待产品决策。
- **真实短信/邮件验证码通道**：未接（无通道账号）；sender 接口+开发管线已落地且明确非生产。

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

## 深挖 bug 轮（2026-12-24，本地未推）

三路并行复现（状态机/并发/越权、边界输入、模型输出/数据一致性/前端静态），
只修复现确认的：SPA 静态前缀穿越、settings 毒化、数值证据子串误判、
PII 分片绕过与变体漏检、报告确认不冻结、复核认领无排他、审查创建无幂等、
ToolGuard 在途不去重、多进程 CAS（验证码/复核/编号）+ WAL、解析放大上限、
上传失败孤儿文件、控制字符毒化 DOCX 导出、budget 畸形/覆盖无上限、
MCP structured 未限长、metrics 漏记 500、forgot 枚举、adopt toggle。
测试：190 → **219 passed / 2 skipped**（新增 `tests/test_bug_hunt.py` 29 项）。
暂缓（已记录）：rules 多租户复合主键、通知 per-user 已读、前端 token 存储、
删除合同接口、审计与业务同事务（现为审计失败记日志不拖垮已提交业务）。
