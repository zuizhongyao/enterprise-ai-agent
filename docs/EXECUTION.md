# 执行链路：AI 驱动的日常经营任务执行

本文档回答五个具体问题，并说明执行链路的架构、状态机与演示方式。

**一句话总结**：事件进来 → 确定性代码算出证据 → AI 在任务目录内选一个动作 → 服务端按工具风险等级决定「自动执行 / 等人工 / 直接拒绝」→ 执行落账本 → 24 小时后回查是否真解决。

---

## 一、AI 如何理解业务人员的经营任务？

**不让 AI 理解自然语言任务，而是让事件携带结构化语义。** 这是刻意的设计取舍。

### 入口接收的是事件，不是问题

```http
POST /api/execution/trigger
{
  "task_type": "order_delayed",
  "trigger_ref": "ORD-2026-003",
  "source": "n8n"
}
```

分析型系统的入口是「人提问」，执行型系统的入口是「事件触发」。两者的差别在于：人提问时，问题本身就是上下文；事件触发时，上下文必须由系统从业务库重建。

### 一层映射：task_type → 任务定义

`backend/core/task_catalog.py` 是 AI 的可行动边界。每个 task_type 声明四件事：

| 声明项 | 作用 | 举例（order_delayed） |
| --- | --- | --- |
| `evidence_builder` | 怎么从业务库取证据 | 查订单、物流轨迹、金额、客户联系方式 |
| `required_evidence` | 哪些证据必须有值 | `order_no`、`days_delayed`、`amount`、`status` |
| `allowed_actions` | 允许的动作白名单 | 建工单 / 通知客户 / 升级主管 / 改预计送达 / 登记赔付 |
| `forbidden_actions` | 显式禁止，防幻觉 | `refund`、`cancel_order`、`delete_order`、`change_price` |

### 证据由确定性代码计算，不是模型生成

```python
# backend/core/task_catalog.py
@dataclass
class Evidence:
    data: dict[str, Any]      # 具体数值
    missing: list[str]        # 缺哪些必填项
    facts: list[str]          # 人类可读的事实陈述
```

证据里的每个数字都是 SQL 算出来的：`days_delayed` 是 `today - expected_date` 的天数，`amount` 是订单表的金额字段，`gap` 是 `safety_stock - quantity`。

**为什么重要**：如果让模型从原始 JSON 里「提炼」证据，同一份数据两次运行可能得出不同的 `days_delayed`，那后续所有决策都建立在流沙上。确定性计算 + AI 解释的分层，是这个系统最基础的一条线。

### 证据不足就直接拒绝，不让 AI 猜

```python
# backend/agents/execution_orchestrator.py
if not evidence.complete:
    return TriggerResponse(
        status="rejected_insufficient_evidence",
        message=f"证据不足，未执行：{', '.join(evidence.missing)}",
    )
```

实测：触发 `P-NOT-EXIST` 返回 `rejected_insufficient_evidence`，`P-102`（库存 200，不低于安全线 50）返回 `rejected_insufficient_evidence`——因为 `is_low` 为假，证据本身不支持「这是低库存事件」这个前提。

---

## 二、AI 如何调用财务、物流和运营能力？

**通过带风险规格的工具注册表，而不是让模型直接操作数据库。**

### 工具即能力边界

`backend/core/tool_registry.py` 的 `ToolSpec` 给每个工具声明元数据：

```python
@dataclass
class ToolSpec:
    name: str
    description: str
    func: Callable
    risk_level: RiskLevel          # L0 / L1 / L2
    params_model: type[BaseModel]  # 参数校验模型
    idempotent: bool = True        # 是否可安全重试
    compensable: bool = False      # 失败能否补偿
    compensator: Callable | None = None
    timeout: float = 10.0
```

### 10 个工具，跨三个业务域

| 风险 | 工具 | 所属域 | 说明 |
| --- | --- | --- | --- |
| L0 | `query_order_detail` | 物流 | 查订单与物流轨迹 |
| L0 | `query_inventory` | 物流 | 查库存与安全线 |
| L0 | `query_finance_snapshot` | 财务 | 查收入/利润快照 |
| L0 | `query_open_tickets` | 运营 | 查未关闭工单 |
| L0 | `query_policy` | 运营 | 查经营规程阈值 |
| L1 | `create_ticket` | 运营 | 建工单（业务层二次去重） |
| L1 | `send_notification` | 运营 | 发通知（落本地通知表） |
| L1 | `create_todo` | 运营 | 建待办 |
| L1 | `update_expected_date` | 物流 | 改预计送达 |
| L2 | `mark_order_compensated` | 财务 | 登记赔付金额（不真付款） |

### 三级风险闸门：谁能自动做，谁必须等人

| 等级 | 定义 | 系统行为 |
| --- | --- | --- |
| **L0** | 只读，无副作用 | 自动执行，无需记录幂等键 |
| **L1** | 可逆写，有幂等保护 | 自动执行，幂等键防重，失败可补偿 |
| **L2** | 不可逆 / 涉及钱 | 停住等人工确认，超时自动放弃（`expired`） |

### 参数校验是硬门槛

```python
# backend/agents/executor_agent.py
params = tool_spec.params_model(**decision.params)  # Pydantic 校验
```

模型给出的参数必须先通过 Pydantic 模型校验才能进执行。缺字段、类型错、超范围，全部在这一步被拦下，不会带着残缺参数去改真实状态。

### 关于「调用财务能力」的诚实说明

`mark_order_compensated` **只登记赔付金额，不发起真实付款**。这是一个刻意的安全边界：真实付款需要对接支付网关、走审批流、有对账机制，超出这个项目的合理范围。

系统的价值在于「决策 + 闸门 + 账本 + 核销」这条链路，付款动作可以替换成任何真实实现，链路本身不变。

---

## 三、AI 如何根据执行结果决定下一步操作？

**每步执行结果都回写账本，决策依据是「账本里的事实」，不是「模型的记忆」。**

### 步级审计：一次任务的所有动作都留痕

```python
# backend/models/execution.py
class ExecutionStep(Base):
    step_no: int          # 第几步
    step_type: str        # query / decide / execute / reconcile
    tool_name: str
    tool_params: str
    tool_result: str
    status: str           # success / failed / skipped / uncertain
    duration_ms: int
    error_message: str
```

实测量的一个成功任务（`TASK-20261209-0004`）：

```
1  query    -                  success   0ms
2  decide   -                  success   0ms
3  execute  create_todo        success  11ms   → 回执 TODO-3，负责人 采购部
4  decide   -                  skipped   0ms
5  decide   -                  skipped   0ms
```

第 4、5 步 `skipped` 是因为 `MAX_STEPS_PER_TASK=6` 限制下已达成目标，不再继续。**步数上限是硬约束**，防止模型陷入「无限补充取证」的循环。

### 三种结果，三条分叉

| 执行结果 | 系统判断 | 下一步 |
| --- | --- | --- |
| `ok=True, uncertain=False` | 执行成功 | 写回执 → 任务 `succeeded` → 排入核销队列 |
| `ok=False, uncertain=True` | **不确定态**（超时等） | **不重试**，用幂等键反查外部真实状态 |
| 抛异常 | 执行失败 | 尝试补偿 → 转人工 `needs_human` |

### 不确定态：超时 ≠ 失败

这是执行型系统最容易出错的地方。工具调用超时的时候，外部系统可能已经创建了工单，只是响应没回来。此时如果「重试」，就会创建两张工单。

```python
# backend/agents/executor_agent.py
except TimeoutError:
    # 不重试，先反查
    found = lookup_by_receipt(db, tool_name, task_no)
    if found:
        return ToolResult(ok=True, receipt=found.receipt, ...)  # 外部已成功
    return ToolResult(ok=False, uncertain=True, ...)           # 真不确定
```

`lookup_by_receipt(db, tool_name, task_no)` 用任务号作为幂等键反查：如果外部系统里已经有带这个任务号的记录，说明创建成功了，只是响应丢了。

实测用例 `test_timeout_but_created_lookup_hit`：注入超时异常，但模拟外部已创建工单，系统反查命中后**按成功处理**，不重复创建。

### 核销：动作生效 ≠ 问题解决

建了工单不代表订单不再延迟。系统在 `reconcile_after_hours=24` 后回查：

```python
def check_order_reconciled(db, order_no) -> tuple[bool, dict]:
    has_open_ticket = ...   # 有未关闭工单
    still_delayed = ...     # 订单仍是 delayed 状态
    return (has_open_ticket and not still_delayed), {...}
```

- 通过 → `reconciled_ok`
- 不通过 → `reconciled_bad` + **生成跟进任务交人工**，不自动重试原动作

**为什么不自动重试**：核销失败说明「这个动作对这个问题是无效的」，重试同一个动作只会重复无效劳动。生成跟进任务，把「为什么无效」交给人工判断。

---

## 四、哪些工作可以自动完成，哪些必须交给人工？

**界线由工具的风险等级划定，且风险等级由服务端唯一裁定。**

### 自动完成的（L0 + L1）

- 所有查询取证（订单、库存、财务快照、工单、规程）
- 建工单、发通知、建待办、改预计送达

这些的共同点：**错了能改回来**。工单可以关，通知可以撤回，待办可以删，预计送达可以再改。

### 必须人工的（L2 + 特定条件）

| 场景 | 为什么必须人工 |
| --- | --- |
| `mark_order_compensated`（登记赔付） | 涉及钱，不可逆 |
| 核销失败后的跟进任务 | 「动作无效」的原因需要人的判断 |
| 不确定态无法反查命中 | 外部状态未知，盲动风险高 |
| 连续失败触发熔断 | 说明系统性异常，需要人看 |

### 风险等级服务端唯一真相

模型在决策时会自报一个 `risk_level`，但服务端**不采信**：

```python
# backend/agents/executor_agent.py —— 第 4 道校验
server_risk = tool_registry.spec(tool_name).risk_level   # 服务端读取
if server_risk != decision.risk_level:
    # 记录差异，以服务端为准，并告警
    task.model_risk_level = decision.risk_level
    decision.risk_level = server_risk
```

实测：模型对 `mark_order_compensated` 自报 `L1`，服务端按 `ToolSpec` 强制升为 `L2`，任务进 `awaiting_approval`。`model_risk_level` 字段留下原始自报值作为对照证据。

**这条设计的含义**：模型可以「不知轻重」，但它没有权限把自己的错误判断变成绕过闸门的通行证。

### 审批有 TTL，超时自动放弃

```python
approve_deadline = now + APPROVAL_TTL_MINUTES  # 默认 120 分钟
```

`expire_overdue_approvals()` 把超时未审批的任务改成 `expired`。**不做的事**：不自动批准，不静默执行，不无限等待。

### AI 也可以说「不需要动作」

```python
class NoAction(BaseModel):
    reason: str
```

模型可以返回 `no_action`，任务状态 `no_action_needed`。这是执行型系统的安全阀——如果强行要求每个事件都产出一个动作，模型会在不该动的时候也硬凑一个动作。

---

## 五、AI 执行失败时，系统如何恢复或降级？

**四层防护，从轻到重。**

### 第一层：幂等键，防重复副作用

```python
# 时间窗按任务类型配置：≤24h 用小时粒度，否则用天粒度
key = sha256(f"{task_type}:{trigger_ref}:{action}:{window}").hexdigest()
```

`ExecutionTask.idempotency_key` 是唯一索引。同一对象、同一动作、同一时间窗内，第二次触发直接返回既有任务，不产生任何副作用。

实测：连续两次触发 `P-101` / `inventory_low`，第二次返回 `duplicate=true`，`task_no` 相同，工单数量不变。

工具层还有第二道去重：`create_ticket` 在业务代码里再查一次「同订单 + 同原因 + 状态 open」，防止幂等键配置失误导致重复建单。

### 第二层：补偿，把可逆动作撤回

```python
@dataclass
class ToolSpec:
    compensable: bool = False
    compensator: Callable | None = None
```

失败时如果工具声明了 `compensable`，调 `compensator` 撤销：

- `send_notification` → 通知置为 `revoked`
- `create_ticket` → 工单置为 `cancelled`

**做不到的事**：不做全量自动回滚。真实系统里的动作跨越多个外部系统，没有分布式事务，只能对「明确知道怎么撤销的动作」做定向补偿，其余转人工。

### 第三层：状态机，禁止非法迁移

```python
ALLOWED_TRANSITIONS = {
    "pending_decision": {
        "awaiting_approval", "executing",
        "rejected_insufficient_evidence", "rejected_illegal_action",
        "failed", "needs_human",
    },
    "awaiting_approval": {"executing", "rejected_by_human", "expired"},
    "executing": {"succeeded", "failed", "compensating", "needs_human"},
    "compensating": {"rolled_back", "needs_human"},
    "succeeded": {"reconciling", "reconciled_ok", "reconciled_bad"},
    "failed": {"reconciling", "needs_human", "executing"},
    "reconciling": {"reconciled_ok", "reconciled_bad"},
    "needs_human": {"executing", "rolled_back", "reconciled_bad"},
}
```

非法迁移抛 `StateTransitionError`。状态不是散落在各处的字符串赋值，而是一张显式的表——这是「可审计」的前提。

### 第四层：熔断，防止系统性雪崩

```python
if consecutive_failures >= CIRCUIT_BREAKER_THRESHOLD:  # 默认 3
    circuit_open_until = now + CIRCUIT_BREAKER_COOLDOWN_MINUTES  # 默认 30
```

同一 `task_type` 连续失败 3 次 → 熔断 30 分钟。期间该类型的所有触发直接拒绝，不进入决策。

**为什么按 task_type 熔断而不是全局**：`order_delayed` 挂了不该影响 `inventory_low`。熔断粒度体现的是「故障域」的判断。

### 降级路径总结

```
正常：事件 → 证据 → 决策 → 闸门 → 执行 → 核销
                     ↓ 证据不足          ↓ 不确定态
                  拒绝（不猜）      反查（不盲重试）
                     ↓ 执行失败          ↓ 核销未通过
                  补偿 → 转人工      生成跟进任务
                     ↓ 连续失败
                  熔断 30 分钟
```

每一层降级都指向同一个原则：**不确定的时候停下来问人，而不是猜一个继续跑。**

---

## 六、架构总览

```
┌──────────────────────────────────────────────────────────┐
│  触发层  POST /api/execution/trigger  /  scan            │
│          （n8n / Webhook / 定时巡检 推入结构化事件）       │
└────────────────────────┬─────────────────────────────────┘
                         ▼
┌──────────────────────────────────────────────────────────┐
│  取证层  task_catalog.evidence_builder()                 │
│          纯 SQL 计算 → Evidence(data / missing / facts)   │
│          ✗ 证据不完整 → rejected_insufficient_evidence    │
└────────────────────────┬─────────────────────────────────┘
                         ▼
┌──────────────────────────────────────────────────────────┐
│  决策层  ActionDecider.decide()                          │
│          prompt 含 allowed_actions + forbidden_actions    │
│          四道校验：Pydantic → 白名单 → 证据 → 风险覆盖     │
└────────────────────────┬─────────────────────────────────┘
                         ▼
┌──────────────────────────────────────────────────────────┐
│  闸门层  服务端按 ToolSpec.risk_level 裁定                │
│          L0/L1 → 自动   L2 → awaiting_approval（TTL）     │
└────────────────────────┬─────────────────────────────────┘
                         ▼
┌──────────────────────────────────────────────────────────┐
│  执行层  Executor.run_action()                           │
│          幂等键 → 参数校验 → 调用 → 回执                  │
│          超时 → lookup_by_receipt 反查（不重试）          │
│          失败 → compensate → needs_human                 │
└────────────────────────┬─────────────────────────────────┘
                         ▼
┌──────────────────────────────────────────────────────────┐
│  账本层  ExecutionTask（业务承诺）/ ExecutionStep（审计）  │
│          agent_logs（技术日志，不合并）                    │
└────────────────────────┬─────────────────────────────────┘
                         ▼
┌──────────────────────────────────────────────────────────┐
│  核销层  reconcile_service（24h 后回查）                  │
│          通过 → reconciled_ok                             │
│          未过 → reconciled_bad + FollowupTask（交人工）   │
└──────────────────────────────────────────────────────────┘
```

### 账本与日志为什么分开

| | `execution_tasks` | `agent_logs` |
| --- | --- | --- |
| 回答的问题 | 我们承诺了什么，兑现了没有 | 模型这次调了什么，花了多久 |
| 生命周期 | 长期（业务凭证） | 短期（可轮转清理） |
| 读者 | 业务方、审计 | 开发、运维 |

合并成一张表的后果：日志膨胀拖慢业务查询，业务字段被技术字段污染，审计时找不到干净的业务视图。

---

## 七、状态机

15 个状态，显式穷举（以 `backend/services/execution_service.py` 为准）：

| 状态 | 含义 | 终态 |
| --- | --- | --- |
| `pending_decision` | 已创建，待决策 | |
| `rejected_insufficient_evidence` | 证据不足，拒绝执行 | ✓ |
| `rejected_illegal_action` | 动作越出目录，拒绝执行 | ✓ |
| `awaiting_approval` | L2，等人工确认 | |
| `rejected_by_human` | 人工拒绝 | ✓ |
| `expired` | 审批超时 | ✓ |
| `executing` | 执行中 | |
| `succeeded` | 执行成功 | |
| `failed` | 执行失败 | |
| `compensating` | 补偿中 | |
| `rolled_back` | 已回滚 | ✓ |
| `needs_human` | 转人工处理 | ✓ |
| `reconciling` | 核销回查中 | |
| `reconciled_ok` | 核销通过 | ✓ |
| `reconciled_bad` | 核销未通过，已生成跟进 | ✓ |

「无需动作」不单独占一个状态：模型返回 `no_action` 时任务落到 `rejected_insufficient_evidence`，`rejection_reason` 里写明原因。少一个状态就少一组迁移边，也少一处可能写错的地方。

---

## 八、API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/execution/task-types` | 列出任务类型及允许动作 |
| GET | `/api/execution/capabilities` | AI 自描述：任务目录 + 工具 + 闸门 |
| POST | `/api/execution/trigger` | 触发单个事件 |
| POST | `/api/execution/scan` | 全量巡检三类事件 |
| GET | `/api/execution/tasks` | 任务账本列表 |
| GET | `/api/execution/tasks/{task_no}` | 单任务详情（含证据 + 步级审计） |
| GET | `/api/execution/pending` | 待人工确认队列 |
| POST | `/api/execution/tasks/{task_no}/approve` | 人工批准并执行 |
| POST | `/api/execution/tasks/{task_no}/reject` | 人工拒绝 |
| POST | `/api/execution/reconcile` | 触发核销回查 |
| GET | `/api/execution/followups` | 跟进任务列表 |
| GET | `/api/execution/health` | 熔断健康度 |
| GET | `/api/execution/evidence/{task_no}` | 单独取证据（风险等级分离） |
| GET | `/api/execution/policies` | 当前生效的判定阈值（AI 决策用的就是这些值） |
| PUT | `/api/execution/policies/{key}` | 改阈值，下一次决策立即生效，不重启不发版 |

所有接口受 `EXECUTION_ENABLED` 开关控制。

### 阈值可运营调整

判定阈值存放在 `business_policies` 表，由 `PolicyService` 统一读取，决策器不再写死数字：

```python
# backend/agents/executor_agent.py
severe_days = self.policy.get_int("logistics.severe_delay_days", 5)
comp_line = self.policy.get_float("logistics.compensation_threshold", 5000.0)
token_timeout = spec.timeout or settings.TOOL_CALL_TIMEOUT
```

实测效果：同一笔订单（逾期 6 天、6000 元），把严重线从 5 天改成 10 天、赔付线从 5000 改成 10 万后，严重度评分从 0.65 归零，决策由「登记赔付（L2）」降为「建工单（L1）」。改表即改判定，代码一行不动。

**边界要说清**：阈值可运营调整的代价是「不可单测断言」。阈值本身能测，但「阈值组合出的判定是否合理」只能靠样本回归——所以 `PUT` 会打 WARNING 日志留痕，真实系统应再加一张变更审计表。

### 严重度评分：为什么不用分类

`order_delayed` 原来只有单点阈值（`expected_date < today`），单一维度判都会误判：

- 逾期 6 天但金额 200 元 → 只看天数会判成「严重」，其实建个工单就够；
- 逾期 2 天但金额 3 万元 → 只看天数会漏掉，其实该升级甚至谈赔付。

`score_order_delay()` 用梯度累加：逾期严重线 +0.35（超两倍再 +0.15）、金额跨赔付线 +0.3（超两倍再 +0.1）、已有未关闭工单 +0.25，截断到 1。让弱信号叠加成强信号，单一弱信号又不直接触发升级。权重同样来自规程表。

---

## 九、演示脚本

### 零 Key 跑通全链路

```bash
python scripts/verify_execution.py
```

10 步验证：L1 自动执行 → 幂等 → 证据缺失 → 证据不支持 → L2 闸门 → 人工批准 → 核销回查 → 账本总览 → 步级审计 → 熔断健康度。

### 坏世界测试

```bash
pytest tests/test_execution_failure.py -v
```

16 个故障注入用例：模型返回非 JSON、目录外动作、证据缺失、前置条件不满足、L2 被标 L1、`no_action` 合法性、幂等无重复副作用、非法状态迁移、工具异常、**超时但外部已创建 → 反查命中按成功**、审批超时、核销失败生成跟进、熔断、步数上限、L2 不经审批不可执行、人工拒绝终态。

### 前端执行台

菜单「执行台」，包含：四个统计卡、事件触发（任务类型标签 + 触发/巡检/刷新）、可折叠的「AI 可行动边界」、待人工确认队列（批准/拒绝）、任务账本、跟进任务、单任务详情（证据 JSON + Timeline 步级审计 + 立即核销）。

**最值得看的一个画面**：点开一个 `succeeded` 任务的详情，能看到「AI 说库存低于安全线 5 件，创建补货待办；它建了，回执是 TODO-3；执行了 11ms」。

---

## 十、明确的边界

这个系统**不做**的事，以及原因：

| 不做 | 原因 |
| --- | --- |
| 真实付款 | 需支付网关 + 审批流 + 对账，超出范围；链路本身可替换 |
| 全量自动回滚 | 跨系统无分布式事务，只能定向补偿 |
| 让 AI 自由生成动作 | 幻觉会变成事故；白名单是硬约束 |
| 自动重试失败动作 | 超时 ≠ 失败，重试会制造重复副作用 |
| 按日志表统计业务 | 账本与日志职责不同，不合并 |
| 无限步数取证 | 步数上限防死循环 |
| 采信模型自报的风险等级 | 模型可「不知轻重」，闸门由服务端裁 |