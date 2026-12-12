# 系统架构设计文档

## 1. 项目定位

**两段式：分析层回答「发生了什么」，执行层回答「接下来谁去做什么」。**

- **分析层**：将企业财务、物流、运营数据接入 AI Agent，实现自动数据处理、智能分析、异常预警和自动报告。
- **执行层**：事件触发 → 确定性代码算出证据 → AI 在任务目录内选动作 → 服务端按工具风险等级决定闸门 → 执行落账本 → 24h 后核销回查。

分析层的架构见本文第 2-6 节；执行层的完整说明（含状态机、五问答案、坏世界测试）见 [EXECUTION.md](EXECUTION.md)。

## 2. 分层架构

```
┌─────────────────────────────────────────────────────┐
│  展示层    React + Ant Design（7 页面 Dashboard）      │
├─────────────────────────────────────────────────────┤
│  接口层    FastAPI（REST / CORS / 认证 / 日志 / 异常）  │
├─────────────────────────────────────────────────────┤
│  编排层    总控 Agent（LangGraph StateGraph）          │
│           └─ 意图识别 → 任务规划 → 路由 → 汇总         │
│           执行链路 Orchestrator（事件驱动，非对话）     │
│           └─ 触发 → 取证 → 决策 → 闸门 → 执行 → 核销   │
├─────────────────────────────────────────────────────┤
│  Agent 层  财务 / 物流 / 运营 Agent（分析）            │
│           ActionDecider + Executor（执行决策与落地）   │
│           └─ 统一基类：LLM 调用 + 执行日志 + 异常处理   │
├─────────────────────────────────────────────────────┤
│  Service 层 业务计算与数据访问（Python 确定性计算）      │
│           └─ Agent 不直接访问数据库                    │
├─────────────────────────────────────────────────────┤
│  数据层    PostgreSQL / SQLite + Redis + n8n          │
│           9 张分析表 + 6 张执行账本表                  │
└─────────────────────────────────────────────────────┘
```

**关键设计决策：**

| 决策 | 理由 |
| --- | --- |
| 业务计算交给 Python，AI 只做理解与解释 | 避免 AI 编造财务数据；金额/超时/异常由规则确定性计算 |
| 用 LangGraph 管理总控 Agent | 有状态、可检查、可控制的业务流程，而非自由对话 |
| Service 层隔离数据库 | Agent 无直接 DB 权限，满足安全与权限控制 |
| Pydantic 约束 Agent 输入输出 | 结构化契约，便于汇总和前端消费 |
| agent_logs 记录每次执行 | 可观测，展示 Agent 执行过程 |
| mock LLM 模式 | 无 API Key 也能零成本跑通全链路与测试 |
| **执行动作走任务目录白名单** | 目录外动作一律拒绝，否则幻觉变成事故 |
| **风险等级由服务端按 ToolSpec 裁定** | 模型可自报，但不采信；模型无权限绕过闸门 |
| **执行结果落账本而非日志表** | 账本回答「承诺兑现没有」，日志回答「调了什么」，读者与生命周期不同 |
| **超时先反查再决定** | 超时≠失败，盲重试会制造重复副作用 |

## 3. 总控 Agent 执行流程（LangGraph）

```mermaid
flowchart TD
    A[用户输入] --> B[plan 节点: 意图识别]
    B --> C{agents_to_call}
    C -->|finance| D[call_finance]
    C -->|logistics| E[call_logistics]
    C -->|operations| F[call_operations]
    D --> G{还有未调用?}
    E --> G
    F --> G
    G -->|是| C
    G -->|否| H[summarize: 结构汇总]
    H --> I[综合报告 + top_issues]
    I --> J[(reports 表)]
```

- **意图识别**：关键词规则（确定性，不让 AI 猜）。"经营/综合/整体"触发全模块调用。
- **路由**：条件边依次调用各业务节点，每个节点执行后回到 router，直到全部完成。
- **降级**：单个业务 Agent 失败记录 error，不中断整体汇总。

## 4. 数据库 ER 图

```mermaid
erDiagram
    User ||--o{ Employee : ""
    Employee ||--o{ Task : "分配"
    Order ||--o{ Logistics : "对应多条物流"
    Order ||--o{ ExceptionTicket : "产生工单"
    Inventory ||--o| Order : "商品"
    FinanceRecord }o--|| Report : "汇总入"
    AgentLog }o--|| Report : "执行记录"

    User {
        int id PK
        string name
        string role
    }
    Employee {
        int id PK
        string employee_id UK
        string name
        string department
    }
    Task {
        int id PK
        int employee_id FK
        string title
        string status
        datetime deadline
    }
    Order {
        int id PK
        string order_no UK
        float amount
        string status
    }
    Logistics {
        int id PK
        int order_id FK
        string tracking_status
        date expected_date
    }
    ExceptionTicket {
        int id PK
        int order_id FK
        string reason
        string severity
    }
    Inventory {
        int id PK
        string product_id UK
        int quantity
        int safety_stock
    }
    FinanceRecord {
        int id PK
        date date
        string category
        float amount
        string type "income/expense"
    }
    AgentLog {
        int id PK
        string agent_name
        string tool_name
        string execution_status
        float execution_time
    }
    Report {
        int id PK
        string type
        string title
        text content
    }
```

## 5. 数据流

**财务闭环**：Excel 上传 → Pandas 清洗 → finance_records 入库 → Python 计算指标 → 财务 Agent 调 LLM 解释 → reports 入库 → Dashboard 展示

**物流闭环**：订单查询 → 规则检测延迟/低库存 → Agent 解释 → 幂等创建工单 → 审批日志 → n8n 预警通知

**运营闭环**：任务查询 → 完成率/延期统计 → Agent 生成日报 → reports 入库 → 部门完成率展示

**总控闭环**：问题输入 → 意图识别 → 路由三 Agent → 结构化结果汇总 → top_issues → 综合报告入库 → 前端时间轴展示执行过程

## 6. 部署架构

Docker Compose 编排 5 个服务：backend（FastAPI）、frontend（React）、postgres、redis、n8n。统一前缀 `${EAI_PREFIX}` 隔离命名，部署前冲突预检，端口可配置。详见 `DEPLOY_LINUX.md`。
