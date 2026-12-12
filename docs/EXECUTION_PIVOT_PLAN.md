# 执行化转型规划：从「经营分析」到「AI 驱动的日常经营任务执行」

> 制定日期：2026-12-09
> 前提判断：当前系统是「确定性规则引擎 + 报表 + 4 处末端 LLM 文本生成」。
> 核心转变：入口从「人提问」改为「事件触发」；AI 输出从「一段总结」改为「一次决策 + 一次写入」；交付从「报告」改为「办完并可自证」。
> 约束：不破坏现有 61 个测试；不碰真实付款、对外发布等不可逆的对外动作；mock 模式仍可零 Key 跑通。

---

## 0. 为什么必须新建地基，而不是在现有结构上打补丁

现有 `agent_logs` 记的是「我调用了什么」，这是**技术日志**。执行型系统需要的是「我承诺了什么、兑现了没有」，这是**业务账本**。两者不能合并：

| 维度 | agent_logs（现有） | execution_tasks（新增） |
| --- | --- | --- |
| 回答的问题 | 谁在什么时候调了什么 | 这件事办成了吗 |
| 生命周期 | 一次调用一条，写完即终 | 跨小时/跨天，有状态迁移 |
| 关键字段 | tool_name / 耗时 / error | 幂等键 / 外部回执 / 补偿记录 / 核销结果 |
| 失败含义 | 这条日志是 failed | 责任未了结，需人工接手 |

结论：`agent_logs` 保留原样（技术可观测），新增 `execution_tasks` + `execution_steps` 作为业务账本。**不做替换，做分工。**

---

## 1. 目标结构

```
事件源（n8n 定时 / Webhook / 手动触发）
   │
   ▼
[识别] TaskClassifier        规则判定任务类型，不从让模型猜类型
   │  产出：task_type + trigger_payload + evidence 快照
   ▼
[决策] ActionDecider        AI 在「任务目录允许的动作集」内选动作
   │  产出：{action, params, risk_level, rationale, evidence_refs}
   │  校验：Schema + 白名单 + 证据完整性
   ▼
[闸门] RiskGate             L0 放行 / L1 放行+幂等 / L2 阻塞进待确认
   │
   ▼
[执行] Executor             幂等键去重 → 执行 → 记录外部回执
   │
   ├──成功──→ [核销] Reconciler 回查业务状态 → reconciled_ok / reconciled_bad
   └──失败──→ [补偿] Compensator 撤销前序动作 → rolled_back / needs_human
```

四个不可省略的组件：**任务目录（可做什么）**、**动作决策（做什么）**、**风险闸门（能不能做）**、**核销（做成了没）**。

---

## 2. 数据模型（新增两张表）

### 2.1 `execution_tasks` — 业务账本

文件：`backend/models/execution.py`（新增）

```python
class ExecutionTask(Base):
    __tablename__ = "execution_tasks"

    id: int
    task_no: str            # TASK-20261209-0001，唯一
    task_type: str          # order_delayed / inventory_low / ar_overdue / task_overdue
    trigger_source: str     # n8n / webhook / manual
    trigger_payload: str    # JSON：触发时的业务对象快照
    trigger_ref: str        # 业务主键，如 ORD-2026-003，便于回查

    evidence: str           # JSON：决策依据（确定性计算结果，非 AI 生成）
    decided_action: str     # 从任务目录中选出的动作名
    action_params: str      # JSON
    risk_level: str         # L0 / L1 / L2
    rationale: str          # AI 给出的决策理由（用于审计，不参与执行逻辑）

    idempotency_key: str    # 唯一索引，见 3.3
    status: str             # 见 2.3 状态机
    external_receipt: str   # JSON：外部系统的返回（工单号、消息 ID 等）
    compensation: str       # JSON：补偿动作与结果
    reconcile_result: str   # JSON：核销时的实际业务状态

    retry_count: int = 0
    created_by: str = "agent"
    approved_by: str = ""
    approve_deadline: datetime | None
    executed_at: datetime | None
    reconciled_at: datetime | None
    created_at / updated_at
```

### 2.2 `execution_steps` — 步级审计

一个任务可能有多步（查证据 → 建工单 → 通知）。步级留痕用于回答「到底哪一步出了问题」。

```python
class ExecutionStep(Base):
    __tablename__ = "execution_steps"

    id: int
    task_id: int            # FK execution_tasks.id
    step_no: int
    step_type: str          # query / decide / execute / compensate / reconcile
    tool_name: str
    tool_args: str
    tool_result: str
    status: str             # success / failed / skipped
    error_message: str
    duration_ms: int
    created_at
```

### 2.3 状态机（必须穷举，不允许隐式状态）

```
pending_decision
   ├─ 证据不足 → rejected_insufficient_evidence  （终态，需人工）
   ├─ 动作不在目录 → rejected_illegal_action    （终态，告警）
   ├─ L0/L1 → executing
   └─ L2 → awaiting_approval
              ├─ 人工批准 → executing
              ├─ 人工拒绝 → rejected_by_human    （终态）
              └─ 超时未处理 → expired            （终态，转人工）

executing
   ├─ 成功 → succeeded
   └─ 失败 → compensating → rolled_back / needs_human

succeeded → reconciling → reconciled_ok / reconciled_bad
```

**设计要点**：`expired` 是必须的终态。L2 动作等待审批超时后**自动放弃**，不是「保持等待」。执行型系统里，一个永远悬着的待办比明确失败更危险。

### 2.4 迁移方式

现在 `main.py:19` 用 `Base.metadata.create_all()` 自动建表，新增表无需手工迁移即可生效。历史数据不受影响。生产应上 Alembic，这一点在文档里注明即可。

---

## 3. 工具分级与幂等（核心机制）

### 3.1 工具元数据规范

改造 `backend/core/tool_registry.py`，从「函数名字典」升级为「带风险属性的工具规格」。

```python
@dataclass
class ToolSpec:
    name: str
    description: str
    risk_level: Literal["L0", "L1", "L2"]
    params_model: type[BaseModel]     # 参数强校验
    idempotent: bool                  # 写操作必须 True
    compensable: bool                 # 是否可撤销
    compensator: Callable | None      # 撤销函数
    timeout: float = 10.0
```

### 3.2 三级闸门

| 级别 | 定义 | 处理 | 本项目实例 |
| --- | --- | --- | --- |
| L0 | 只读，不改状态 | 自动放行 | `query_orders` `query_inventory` `query_finance` `query_tickets` `query_policy`(RAG) |
| L1 | 可逆写，有幂等键 | 自动执行 + 账本 + 可撤销 | `create_ticket` `update_order_status` `send_notification` `create_todo` |
| L2 | 不可逆 / 对外承诺 | 阻塞，人工确认，超时放弃 | `mark_order_compensated`(涉及金额) `close_customer_account` |

**明确不做**：真实付款、真实对外发布、真实写 ERP。这三类没有演示价值，只有风险。L2 用「待确认队列」演示「AI 想动手但停在门口」，说服力反而更强。

### 3.3 幂等键规范

```
idempotency_key = sha256(f"{task_type}:{trigger_ref}:{decided_action}:{业务时间窗}")
```

例如订单延迟：`order_delayed:ORD-2026-003:create_ticket:2026-12-09`。

- 同一时间窗内重复触发 → 返回已有任务，`execution_steps` 记 `skipped(duplicate)`。
- 时间窗按任务类型配置（工单按天，通知按小时），避免「同一个问题每天报一次」或「一天报十次」。
- 现有 `logistics_service.py:84-94` 的工单去重逻辑（`order_id + reason + open`）保留，作为**第二道防线**：即便幂等键失效，业务层仍不产生重复工单。

### 3.4 执行超时与不确定态

必须有第三种结果：**不确定**（发出了但没收到响应）。

```
tool 调用超时
  → 标记 step.status = unknown
  → 用幂等键向外部系统反查（而不是盲重试）
      ├─ 查到已创建 → 记为 success，回填回执
      ├─ 查到不存在 → 允许重试一次
      └─ 查不到（外部也不支持查）→ needs_human，绝不盲重试
```

这条规则写进代码注释，是执行型系统的基本自觉。

---

## 4. 任务目录（可控性的边界）

文件：`backend/core/task_catalog.py`（新增）

**AI 不得自由发明动作。** 每个任务类型只暴露一份固定动作集，目录之外一律拒绝。

```python
TASK_CATALOG = {
    "order_delayed": {
        "name": "订单物流超时",
        "detector": detect_delayed_orders,        # 复用现有 Service
        "required_evidence": ["order_no", "days_overdue", "status"],
        "allowed_actions": {
            "create_ticket":        {"tool": "create_ticket", "risk": "L1"},
            "notify_customer":      {"tool": "send_notification", "risk": "L1",
                                     "requires": ["customer_contact"]},
            "escalate_supervisor":  {"tool": "create_todo", "risk": "L1"},
            "update_expected_date": {"tool": "update_order_status", "risk": "L1"},
        },
        "forbidden_actions": ["refund", "cancel_order"],   # 显式禁止，防模型幻觉
    },
    "inventory_low": {...},
    "task_overdue": {...},
}
```

三道校验，任何一道不通过即 `rejected_illegal_action`：

1. **白名单**：`action ∈ allowed_actions`
2. **证据完整性**：`required_evidence` 全部非空。**缺证据不许执行**，这是与分析型最大的区别——分析可以存疑，执行必须齐全。
3. **动作前置条件**：`requires` 字段声明的依赖（如通知客户必须有联系方式）

---

## 5. 决策层改造

### 5.1 替换 `_explain`

现在 `base_agent.py:52-61` 输出 `{summary, risks, suggestions}`，改造为：

```python
class ActionDecision(BaseModel):
    action: str                          # 必须在 allowed_actions 内
    params: dict                         # 传给工具的实参
    risk_level: Literal["L0", "L1", "L2"]
    rationale: str                       # 决策理由（审计用）
    evidence_refs: list[str]             # 引用了哪些证据字段
    confidence: float = Field(ge=0, le=1)

class NoAction(BaseModel):
    reason: str                          # 明确表示「不需要动作」
    missing_evidence: list[str]
```

**关键**：模型可以返回 `NoAction`。允许「什么都不做」是执行型系统的安全阀——很多问题本来就不该自动处理。

### 5.2 Prompt 约束

```
你在受控的动作目录内工作。可选动作仅限：{allowed_actions}
规则：
1. 只能从上述动作中选择，不得发明新动作。
2. 若 required_evidence 中有字段为空，返回 NoAction 并说明缺什么。
3. 涉及金额或对外承诺的动作，risk_level 必须标 L2。
4. 只引用 evidence 中出现的数值，不得推算未给出的数据。
输出严格 JSON，符合 ActionDecision 或 NoAction 之一。
```

### 5.3 校验顺序（Pydantic 之后还有三道）

```
模型原始输出
 → JSON 解析（复用 llm_service.generate_json 修复重试）
 → Pydantic 校验（字段/类型/枚举）
 → 白名单校验（action ∈ allowed）
 → 证据完整性校验
 → 风险等级复核（L2 的动作被标成 L1 → 强制升级为 L2，以服务端定义为准）
```

**最后一条很重要**：风险等级由工具元数据决定，不由模型声明决定。模型说这是 L1 也没用，服务端按 `ToolSpec.risk_level` 覆盖。

---

## 6. 核销（差异化最强的一环）

文件：`backend/services/reconcile_service.py`（新增）

**没有核销的系统只是通知器。** AI 建了工单，工单关了吗？这才是闭环。

```python
async def reconcile_pending(older_than_hours: int = 24) -> dict:
    """扫描已执行但未核销的任务，回查业务状态。"""
    for task in 待核销任务:
        actual = 回查业务状态(task.trigger_ref)      # 例如订单是否已恢复在途
        expect = task.expected_outcome               # 决策时声明的期望结果
        if matches(actual, expect):
            task.status = "reconciled_ok"
        else:
            task.status = "reconciled_bad"
            # 生成跟进任务，而不是重试原动作
            create_followup(task, reason="动作已执行但业务状态未改善")
```

三类核销判据：

| 任务类型 | 期望结果 | 回查方式 |
| --- | --- | --- |
| `order_delayed` + `create_ticket` | 存在 open 工单 | 查 `exception_tickets` |
| `order_delayed` + `notify_customer` | 通知已送达 | 查通知记录 status |
| `inventory_low` + `create_todo` | 补货任务已存在 | 查 `tasks` |

触发方式：n8n 每小时调用一次 `POST /api/execution/reconcile`，或 FastAPI 内置 `BackgroundTasks`（演示够用，生产用 Celery/APScheduler，文档中注明）。

**核销失败的语义**：不是「AI 又错了」，而是「动作执行了但问题没解决」——这正好是升级到人工的好时机。

---

## 7. 失败路径与熔断

### 7.1 必须处理的六种异常

| 异常 | 处理 |
| --- | --- |
| 工具调用超时，可能有副作用 | 幂等键反查，不盲重试（见 3.4） |
| 部分成功（3 单成功，第 4 单失败） | 已在账本的动作保留并留痕，后续标记 `needs_human`，**不自动回滚前 3 单**（回滚本身也会产生新风险） |
| 模型给出非法动作 | `rejected_illegal_action` + 告警，不静默降级到默认动作 |
| 模型输出非 JSON 两次 | 复用现有修复重试，仍失败则 `rejected`，不执行 |
| 证据缺失 | `rejected_insufficient_evidence`，进人工队列 |
| 幂等键重复触发 | 返回已有任务，`skipped` |

### 7.2 熔断

```python
class TaskTypeState(Base):        # 或独立小表 task_type_health
    task_type: str
    consecutive_failures: int
    circuit_open_until: datetime | None
```

规则：同一 `task_type` 连续失败 3 次 → 熔断 30 分钟，期间新事件直接进人工队列并告警。这防止「外部系统挂了 → AI 每小时疯狂重试 200 次」。

把 `config.py:43` 那个从未被读取的 `MAX_TOOL_CALLS` 真正接上，作为单任务步数上限（建议 6）。

---

## 8. 接口设计

保留现有全部接口（61 个测试依赖）。新增：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/execution/trigger` | 事件入参触发任务（n8n / Webhook 调用） |
| `GET` | `/api/execution/tasks` | 账本列表（支持 status / task_type 过滤） |
| `GET` | `/api/execution/tasks/{task_no}` | 单任务全链路（含 steps） |
| `POST` | `/api/execution/tasks/{task_no}/approve` | L2 人工批准 |
| `POST` | `/api/execution/tasks/{task_no}/reject` | L2 人工拒绝 |
| `GET` | `/api/execution/pending` | 待确认队列 |
| `POST` | `/api/execution/reconcile` | 手动触发核销（运维接口） |
| `GET` | `/api/execution/health` | 熔断状态与失败率 |

**`trigger` 入参设计**：不接收自由文本，接收结构化事件。

```json
{
  "task_type": "order_delayed",
  "trigger_ref": "ORD-2026-003",
  "source": "n8n",
  "payload": {"order_no": "ORD-2026-003"}
}
```

让 n8n 传文本进来再让模型解析，等于把不确定性前移，没有意义。

---

## 9. 分阶段执行（先打通一条，再复用）

### P0 地基（约 1 天）

- [ ] 新增 `backend/models/execution.py`：`ExecutionTask` / `ExecutionStep` / `TaskTypeState`
- [ ] `models/__init__.py` 注册（`create_all` 自动建表）
- [ ] `tool_registry.py` 改造为 `ToolSpec` 规格，保留旧 `register` 装饰器做兼容
- [ ] `config.py` 新增：`EXECUTION_ENABLED` / `MAX_STEPS_PER_TASK=6` / `APPROVAL_TTL_MINUTES=120` / `CIRCUIT_BREAKER_THRESHOLD=3`
- [ ] `pytest tests/ -q` 仍 61 passed（只加不改）

**验收**：新表能建出来；旧测试零回归。

### P1 物流延迟单闭环（约 2 天，核心）

只做 `order_delayed` 一个任务类型，把全链路走通。

- [ ] `core/task_catalog.py`：定义 `order_delayed` 目录与 4 个允许动作
- [ ] `core/tool_impls.py`：实现 L0/L1 工具（`query_orders` / `create_ticket` / `send_notification` / `create_todo`），每个带 `ToolSpec`
- [ ] `agents/executor_agent.py`：`ActionDecider`（决策）+ `Executor`（执行）
- [ ] `services/execution_service.py`：账本读写、幂等去重、状态迁移
- [ ] `api/execution.py`：trigger / list / detail / approve / reject
- [ ] L2 动作刻意保留一个（例如「标记订单赔付」），用于演示闸门

**验收**：
- 手动 POST trigger → 账本出现任务 → 状态迁移到 `succeeded`
- 重复 POST 同一事件 → 返回已有任务，不产生新工单
- L2 动作 → 停在 `awaiting_approval`，approve 后继续，超时后 `expired`

### P2 核销与熔断（约 1 天）

- [ ] `services/reconcile_service.py`
- [ ] 核销状态回填，`reconciled_bad` 生成跟进任务
- [ ] 熔断逻辑接入 trigger 入口
- [ ] `MAX_STEPS_PER_TASK` 真正生效

**验收**：构造一个「工单建了但订单仍延迟」的场景，系统能标记 `reconciled_bad` 并生成跟进任务。

### P3 坏世界测试（约 1 天，最有价值）

`tests/test_execution_failure.py`（新增，预计 12-15 用例）。这一组比现有 61 个 happy-path 更能证明能力。

- [ ] 工具返回 500 → 任务 `failed`，不重试爆炸
- [ ] 工具超时 + 外部已创建 → 反查后记为 `success`
- [ ] 工具超时 + 外部查不到 → `needs_human`，不盲重试
- [ ] 模型给出目录外动作 → `rejected_illegal_action`
- [ ] 模型输出非法 JSON 两次 → `rejected`，不执行
- [ ] 证据缺失 → `rejected_insufficient_evidence`
- [ ] 幂等键重复 → `skipped`
- [ ] 连续失败 3 次 → 熔断生效
- [ ] 步数超过上限 → 强制中断
- [ ] L2 动作被模型标成 L1 → 服务端强制升级
- [ ] 部分成功 → 保留已执行动作，标记 `needs_human`
- [ ] 审批超时 → `expired`

**验收**：全部通过；且每个用例都能对应到 7.1 表格中的一行。

### P4 复用铺开（约 1.5 天）

模式验证过后再扩展，避免三条线同时改。

- [ ] `inventory_low`：低库存 → 建补货待办 / 通知采购（L1）
- [ ] `task_overdue`：任务延期 → 提醒责任人 / 升级主管（L1）
- [ ] `ar_overdue`（可选）：应收账款逾期 → 生成催收任务（L1，不碰真实付款）
- [ ] n8n 工作流改为调用 `/api/execution/trigger`，替代现有的「定时算 + 存报告」

### P5 前端执行台（约 1 天）

现有 6 页不变，新增「执行台」页：

- 待确认队列（L2 卡片，显示证据 + AI 理由 + 批准/拒绝）
- 任务流水（状态时间轴：触发 → 决策 → 执行 → 核销）
- 失败看板（`needs_human` / `reconciled_bad` 集中展示）
- 单任务详情：每步的入参、回执、耗时

**面试演示的关键画面**：一个任务卡片，展开后能看到「AI 说要给这个订单建工单，理由是已超时 7 天；它建了，回执是 TK-8821；24 小时后核销发现订单仍在延迟，于是生成了跟进任务」。这一条比任何架构图都有说服力。

### P6 口径同步（0.5 天）

- [ ] README / 简历：定位从「经营分析系统」改为「事件驱动的经营任务执行系统」
- [ ] `docs/ARCHITECTURE.md` 补执行链路
- [ ] `docs/TEST_REPORT.md` 补坏世界测试章节
- [ ] `docs/DEMO_SCRIPT.md` 补执行台演示脚本
- [ ] **简历措辞纪律**：只写「在受控动作目录内选动作、三级闸门、幂等去重、核销回查、故障注入测试」，不写「全自动经营决策」「替代人工」

---

## 10. 时间线与依赖

| 阶段 | 工期 | 依赖 | 产出 |
| --- | --- | --- | --- |
| P0 地基 | 1 天 | 无 | 3 张表 + 工具规格 |
| P1 单闭环 | 2 天 | P0 | 物流延迟全链路可跑 |
| P2 核销熔断 | 1 天 | P1 | 闭环真的闭上 |
| P3 坏世界测试 | 1 天 | P2 | 12-15 个故障用例 |
| P4 复用 | 1.5 天 | P3 | 3-4 个任务类型 |
| P5 前端 | 1 天 | P4 | 执行台 |
| P6 口径 | 0.5 天 | P5 | 文档简历同步 |

合计约 8 个工作日。**P1 结束时就应该能演示**，不要等到 P6 才第一次跑通。

---

## 11. 风险控制

| 风险 | 应对 |
| --- | --- |
| 改造破坏现有 61 测试 | P0 只加不改；每阶段末尾跑一次全量回归 |
| AI 决策不可控 | 任务目录白名单 + 证据完整性 + 风险等级服务端覆盖，三重复核 |
| 演示时外部依赖挂掉 | 所有工具默认走本地 DB，n8n 可选；mock 模式全链路可跑 |
| 账本膨胀 | 加 `created_at` 索引 + 保留期策略（90 天归档），演示数据量下不构成问题 |
| 核销误判（业务状态本来就慢） | 核销时间窗可配（默认 24h），且 `reconciled_bad` 只生成跟进任务，不自动重试 |
| 过度承诺 | 明确不做真实付款/对外发布；所有「对外」动作仅写本地通知表 |
| 变成「AI 随便动生产数据」的负面示范 | L2 全程人工闸门 + 超时放弃 + 完整账本可追责，这三点要在演示中主动讲 |

---

## 12. 完成后的项目定位与自述

**定位**：事件驱动的经营任务执行系统。分析仍保留，但退为执行的前置环节。

**一句话**：
> 系统按事件触发，AI 在受控的动作目录内做选择，可逆动作自动执行且带幂等与账本，不可逆动作停在人工闸门，执行后还会回查是否真的生效；故障注入测试证明它在坏世界里是安全失败的。

**与改造前的差别（这是面试要说清的部分）**：

| | 改造前 | 改造后 |
| --- | --- | --- |
| 入口 | 人提问 | 事件触发 |
| AI 产出 | 一段总结 | 一次决策 + 一次写入 |
| 失败后果 | 结论不准 | 有账本、可补偿、可追责 |
| 能力证明 | 「总结得好」 | 「事办成了，且能自证办成了」 |
| 最难的问题 | 无 | AI 出错怎么办 —— 有代码和测试回答 |

**最容易被追问的三问，提前准备答案**：

1. **「AI 选错动作怎么办？」** → 白名单之外不可能执行；证据不全直接拒绝；L2 永远有人确认；错了有账本可追、有补偿可撤。
2. **「重复触发会不会重复建单？」** → 幂等键 + 业务层二次去重，双保险，有测试用例。
3. **「怎么知道它做的事有效？」** → 核销回查，`reconciled_bad` 会生成跟进任务，不是发完通知就结束。