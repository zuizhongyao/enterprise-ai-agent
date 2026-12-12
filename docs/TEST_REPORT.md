# 测试报告

> 本报告数据来自本地实际运行（Python 3.13 / SQLite / mock LLM），如实记录，未编造效率提升数据。

## 1. 测试总览

| 指标 | 实测值 |
| --- | --- |
| 测试用例总数 | **92** |
| 通过 | 92 |
| 失败 | 0 |
| 执行耗时 | 8.78 秒 |

运行命令：

```bash
pytest tests/ -q
# 92 passed, 17 warnings in 8.78s
```

> 用例演进：55（三业务 Agent 各 10 + 总控 10 + 安全 10 + 冒烟 5）→ 61（补 RAG 6）→ **92**（补执行链路：坏世界 16 + API 15）。

## 2. 用例分布

| 测试文件 | 用例数 | 覆盖范围 |
| --- | --- | --- |
| `test_agents.py` | 30 | 财务/物流/运营三 Agent，每个 10 场景 |
| `test_manager.py` | 10 | 总控 Agent 路由、汇总、降级、可观测 |
| `test_security.py` | 10 | 认证、审批、参数校验、异常处理、日志 |
| `test_smoke.py` | 5 | 基础 API、工具调用、LLM mock |
| `test_rag.py` | 6 | 文档切分、mock 向量检索、空库、API 问答、参数校验、重建索引 |
| **`test_execution_failure.py`** | **16** | **执行链路坏世界故障注入（详见第 8 节）** |
| **`test_execution_api.py`** | **15** | **13 个执行端点 + 旧链路兼容回归** |

## 3. 每个 Agent 的测试场景（各 10 个）

| 场景类型 | 财务 | 物流 | 运营 |
| --- | --- | --- | --- |
| 正常计算 | ✓ | ✓ | ✓ |
| 空数据 | ✓ | ✓ | ✓ |
| 异常/负值数据 | ✓ | - | - |
| 规则正确性 | 分类汇总 | 延迟判定/已送达不误判/未送达判定 | 完成率/延期识别 |
| 幂等去重 | - | ✓（重复检测不重复建工单） | - |
| 模型失败降级 | ✓ | ✓ | ✓ |
| 执行日志落库 | ✓ | ✓ | - |
| 结构化输出 | ✓ | ✓ | ✓ |
| 部门筛选 | - | - | ✓ |
| Excel 解析 | 缺列/类型归一化 | - | - |

## 4. 工程化测试

| 测试项 | 验收标准 | 结果 |
| --- | --- | --- |
| 认证 | 默认放行；开启后错误 token 返回 401、正确 token 放行 | ✓ |
| 审批 | 敏感操作（建工单）记录审批日志 | ✓ |
| 参数校验 | 非法参数返回 422 + 统一错误格式 | ✓ |
| 异常处理 | 404 不泄露堆栈；报告不存在返回 success=false | ✓ |
| 可观测 | 响应含 X-Process-Time-Ms；日志文件生成 | ✓ |

## 5. 量化报告（实测）

| 指标 | 实测值 | 说明 |
| --- | --- | --- |
| 测试用例数 | 55 | 见上表分布 |
| 工具调用成功率 | 100%（100/100，本地 mock 环境） | agent_logs 中 success 状态统计 |
| 平均 Agent 执行耗时 | 0.021 秒 | mock 模式，不含真实 LLM 网络延迟 |
| 工作流执行成功率 | 待虚拟机 n8n 实测 | 本地未运行 n8n，不编造 |
| 模型调用成本 | 0（mock 模式） | 未接真实 API，不编造 |
| 自动化前后人工耗时 | 未测量 | 需真实业务数据对比，不编造 |

> 说明：mock 模式下的耗时和成本不代表生产环境。接入真实 LLM 与 n8n 后需在虚拟机重新采集这些指标。

## 6. 端到端验证

真实 HTTP 联调（uvicorn + urllib）：

- `GET /api/health` → `status: ok, database: connected, llm_provider: mock`
- `POST /api/manager/analyze`（综合经营问题）→
  - 意图识别：综合经营分析
  - 路由：finance / logistics / operations
  - 执行节点：plan → finance → logistics → operations
  - 优先问题：3 条
- 财务指标：收入 376000 / 利润 303500
- 物流：订单 5 / 延迟 2
- 运营：任务 8 / 完成率 50%

前端 React Dashboard 构建成功（Vite build exit 0）；新增知识问答页后重新构建仍成功（exit 0）。

## 7. 真实 LLM 与幻觉防护验证（2026-11-27 补强）

| 项目 | 实测结果 | 说明 |
| --- | --- | --- |
| 4 Agent 端到端验证（mock） | 4/4 通过 | `scripts/verify_real_llm.py`，结果见 `docs/real_llm_run.json` |
| 幻觉陷阱（mock） | 3/3 通过 | `scripts/test_hallucination.py`，结果见 `docs/hallucination_result.json` |
| 4 Agent 端到端验证（qwen3.6-flash 真实模型） | 4/4 通过 | API Key 从 `DASHSCOPE_API_KEY` 环境变量读取，接入地址为百炼兼容端点 |
| 幻觉陷阱（qwen3.6-flash 真实模型） | 3/3 通过 | 首轮误判 2 例为检测脚本假阳性，修复判定逻辑后通过，详见 `docs/REAL_LLM_TEST_REPORT.md` |

**重要口径**：mock 模式的通过只证明链路、契约与输出结构正确；上表真实模型结果才是模型效果的有效证据，耗时为单次运行样本。

## 8. 执行链路坏世界测试（2026-12-09 新增）

执行型系统与演示型系统的分水岭，不在于「正常路径能不能跑通」，而在于**故障路径有没有被真正测过**。这一组 16 个用例专门构造坏世界，`tests/test_execution_failure.py`，全部通过。

| # | 坏世界场景 | 系统应对方 | 断言要点 |
| --- | --- | --- | --- |
| 1 | 模型返回非 JSON | 拒绝决策，不猜测 | 任务进 `needs_human`，无动作执行 |
| 2 | 模型给出目录外动作 | 白名单拦截 | 拒绝 + 记录 `rationale` |
| 3 | 证据字段缺失 | `required_evidence` 校验 | `rejected_insufficient_evidence` |
| 4 | 前置条件不满足（`notify_customer` 需 `customer_contact`，该字段恒空） | 动作级 `requires` 校验 | 拒绝该动作，不静默降级到其他动作 |
| 5 | 模型把 L2 标成 L1 | **服务端按 ToolSpec 强制升 L2** | 任务 `awaiting_approval`；`model_risk_level` 留原始值作对照 |
| 6 | 模型返回 `no_action` | 合法决策，不强制凑动作 | 状态 `no_action_needed`，无副作用 |
| 7 | 同一事件重复触发 | `sha256` 幂等键唯一索引 | `duplicate=True`，`task_no` 相同，工单数不变 |
| 8 | 非法状态迁移 | `ALLOWED_TRANSITIONS` 显式表 | 抛 `StateTransitionError` |
| 9 | 工具执行抛异常 | 转人工 | 状态 `needs_human`，不自动重试 |
| 10 | **工具超时，但外部实际已创建工单** | `lookup_by_receipt` 反查 | **按成功处理**，不重复建单（最关键用例） |
| 11 | L2 审批超时未处理 | TTL 到期自动放弃 | 状态 `expired`，不自动批准 |
| 12 | 执行成功但核销回查未通过 | 生成 `FollowupTask` 交人工 | 状态 `reconciled_bad`，**不重试原动作** |
| 13 | 同 task_type 连续失败 3 次 | 熔断 30 分钟 | `circuit_open=True`，后续触发直接拒绝 |
| 14 | 单任务步数超上限 | `MAX_STEPS_PER_TASK=6` 硬截断 | 步数不超过上限，不死循环 |
| 15 | L2 动作未经审批直接执行 | 闸门前置校验 | 拒绝执行，状态保持 `awaiting_approval` |
| 16 | 人工拒绝 L2 动作 | 终态处理 | 状态 `rejected_by_human`，无任何外部副作用 |

### 第 10 个用例为什么最关键

工具超时是最容易被写错的地方。朴素实现会在超时后重试，而重试意味着**如果第一次其实成功了，就会创建两张工单**——这种 bug 在测试环境往往看不见，一上生产就是重复赔付。

系统对这个场景的处理是：超时后**不重试**，改用任务号作为幂等键去外部系统反查。反查命中说明「第一次其实成功了，只是响应丢了」，按成功处理；反查不到才认为是不确定态，转人工。

这条逻辑的正确性只能靠故障注入证明，健康路径永远暴露不出问题。

### 端到端验证（零 Key）

```bash
python scripts/verify_execution.py
```

10 步实测输出（开跑前清空执行表，保证可重复）：

| 步骤 | 场景 | 实测结果 |
| --- | --- | --- |
| 1 | L1 自动执行（`P-101` 库存 30 < 安全 50） | `succeeded`，回执 `TODO-*` |
| 2 | 同对象重复触发 | `duplicate=True`，`task_no` 不变 |
| 3 | 不存在的对象 `P-NOT-EXIST` | `rejected_insufficient_evidence` |
| 4 | 库存充足对象 `P-100` | `rejected_insufficient_evidence`（证据不支持） |
| 5 | L2 闸门（`ORD-2026-003` 逾期 21 天、7800 元） | `awaiting_approval`，模型报 L1 被服务端升 L2 |
| 6 | 人工批准 | `succeeded` |
| 7 | 核销回查 | `reconciled_bad`，生成跟进任务 |
| 8 | 账本总览 | 任务数、状态分布正确 |
| 9 | 步级审计 | 每步含 `step_type` / `tool_name` / `duration_ms` |
| 10 | 熔断健康度 | 各 task_type 失败计数与熔断状态 |

### 旧链路兼容回归

执行化改造没有破坏既有分析链路，两个回归用例覆盖：

- `GET /api/tools` → 新旧工具合并输出，字段不缺失
- `POST /api/manager/analyze` → 总控 Agent 路由与汇总仍正常

### 前端

`npx vite build` → `✓ built in 22.40s`，`dist/assets/index-*.js` 1,080.75 kB（gzip 344.72 kB）。

执行台页面视觉验证：4 个统计卡、事件触发卡片（3 个任务类型标签）、可折叠「AI 可行动边界」、待人工确认队列（含完整动作名 `mark_order_compensated` 与 AI 理由）、任务账本 6 条、跟进任务 4 条、详情面板（证据 JSON + 步级 Timeline）。
