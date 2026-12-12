# Enterprise AI Agent — 企业智能运营自动化平台

> 事件驱动的经营任务执行系统：AI 在任务目录内自主决策并落地执行，配三级风险闸门、幂等、补偿、核销与熔断。

## 项目定位

**前半段是分析，后半段是执行。** 财务 / 物流 / 运营三个分析闭环回答「发生了什么」，执行链路回答「接下来谁去做什么」。

- **分析层（三个业务闭环）**
  - **闭环 A（财务自动化）**：上传 Excel → 数据清洗 → 入库 → 财务计算 → AI 分析 → 自动生成报告
  - **闭环 B（物流异常）**：获取订单 → 查询物流 → 异常检测 → AI 分析 → 创建工单 → 通知负责人
  - **闭环 C（运营分析）**：获取任务 → 统计完成率 → 分析延期 → AI 生成部门日报
  - **总控 Agent**：汇总三个模块，生成综合经营分析报告

- **执行层（事件驱动的经营任务执行）** ← 核心差异点
  - 事件触发 → 确定性代码算出证据 → AI 在任务目录内选动作 → 服务端按工具风险等级决定「自动执行 / 等人工 / 拒绝」→ 执行落账本 → 24h 后回查是否真解决
  - 三级闸门：L0 只读自动放行 / L1 可逆写自动执行+幂等 / L2 不可逆必须人工确认+超时放弃
  - AI 不可靠性的工程化兜底：幂等键、超时反查不盲重试、失败定向补偿、核销失败转人工、连续失败熔断

**和分析型 Agent 的本质差异**：入口从「人提问」变成「事件触发」；AI 产出从「一段总结」变成「一次决策 + 一次写入」；失败后果从「结论不准」变成「钱已付出」——所以整个执行层的设计重心是**可控性**，不是智能性。

详见 [docs/EXECUTION.md](docs/EXECUTION.md)（含五个核心问题的答案）与 [docs/EXECUTION_PIVOT_PLAN.md](docs/EXECUTION_PIVOT_PLAN.md)（转向规划）。

## 技术栈

| 分层 | 选择 |
| --- | --- |
| 语言 | Python 3.12+（实测 3.13） |
| 后端 | FastAPI |
| 数据库 | PostgreSQL（本地开发默认 SQLite，零配置启动） |
| ORM | SQLAlchemy 2.0 |
| AI 模型 | OpenAI / Claude API（本地默认 mock 模式） |
| Agent | LangGraph |
| 自动化 | n8n |
| 数据处理 | Pandas |
| 部署 | Docker Compose（后端/前端本地构建镜像，前端 Nginx 托管） |

## 一键部署到 Linux 虚拟机

默认安装目录为 `/opt/enterprise-ai-agent`，把项目传到虚拟机后执行：

```bash
cd ~/enterprise-ai-agent
bash deploy.sh
```

脚本自动创建安装目录、同步代码、安装 Docker、启动 5 个服务并初始化数据；重复执行安全（不覆盖已有 `.env` 和数据）。运维用 `bash /opt/enterprise-ai-agent/ops.sh status`。

- **端口**：容器部署的宿主机端口已改为高位端口 `18000 / 15173 / 15432 / 16379 / 15678`，避开旧项目默认的 8000 系列（下方"本地零配置"章节的 8000/5432 是本地直接跑 uvicorn 的端口，与容器部署无关）。
- **镜像加速**：脚本自动配置国内镜像源；推荐在 `.env` 里填阿里云专属地址 `ALIYUN_MIRROR=https://xxxxxx.mirror.aliyuncs.com` 更稳定。

完整说明见 [DEPLOY_LINUX.md](DEPLOY_LINUX.md)。

## 快速开始（本地零配置）

```bash
# 1. 创建虚拟环境
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS/Linux
source .venv/bin/activate

# 2. 安装依赖
pip install -r requirements.txt

# 3. 配置环境变量（可选，不配也能跑）
copy .env.example .env

# 4. 初始化模拟业务数据
python scripts/seed_data.py

# 5. 启动服务
uvicorn backend.main:app --reload --port 8000
```

访问：

- Swagger 文档：http://127.0.0.1:8000/docs
- 健康检查：http://127.0.0.1:8000/api/health
- 工具列表：http://127.0.0.1:8000/api/tools

## 切换到真实配置

在 `.env` 中设置：

```ini
DATABASE_URL=postgresql+psycopg2://user:password@localhost:5432/agent_db
LLM_PROVIDER=openai
LLM_API_KEY=sk-xxxx
LLM_MODEL=gpt-4o-mini
```

## 测试

```bash
pytest tests/ -v
```

## 开发路线（对应 agent-project-playbook 四阶段）

- [x] **阶段一 Day 1-7**：基础架构（后端 + DB + LLM 封装 + Tool Calling）
- [x] **阶段二 Day 8-14**：三个业务 Agent（财务/物流/运营，各 10 测试场景）
- [x] **阶段三 Day 15-21**：总控 Agent（LangGraph）+ n8n 三工作流 + React Dashboard
- [ ] **阶段四 Day 22-30**：工程化加固、完整测试、部署、作品集 ← 当前

## 核心接口速览

| 接口 | 说明 |
| --- | --- |
| `POST /api/finance/analyze` | 财务 Agent 分析 + 报告入库 |
| `POST /api/logistics/analyze` | 物流异常检测 + 幂等工单 |
| `POST /api/operations/analyze` | 运营部门日报 |
| `POST /api/manager/analyze` | **总控 Agent**：意图识别→路由→汇总 |
| `POST /api/rag/ask` | **知识问答**：检索项目文档→带来源回答（RAG） |
| `POST /api/rag/reindex` | 重建知识库索引 |
| `GET /api/agent-logs` | Agent 执行过程日志 |
| `GET /api/reports` | 报告历史 |
| **`POST /api/execution/trigger`** | **执行链路**：事件触发 → 决策 → 闸门 → 执行 |
| **`POST /api/execution/scan`** | **全量巡检三类事件** |
| **`GET /api/execution/capabilities`** | **AI 自描述：任务目录 + 工具 + 闸门** |
| **`GET /api/execution/tasks/{task_no}`** | **单任务详情（证据 + 步级审计）** |
| **`POST /api/execution/tasks/{task_no}/approve`** | **人工批准 L2 动作** |
| **`POST /api/execution/reconcile`** | **核销回查** |
| **`GET /api/execution/policies`** | **当前判定阈值（AI 决策读的就是这些）** |
| **`PUT /api/execution/policies/{key}`** | **改阈值即时生效，不重启不发版** |

## 测试结果

`pytest tests/ -q` → **96 passed**（7.5s）

| 分组 | 数量 | 说明 |
| --- | --- | --- |
| 分析层 | 61 | 财务10 + 物流10 + 运营10 + 总控10 + 安全10 + 冒烟5 + RAG6 |
| **执行链路 · 坏世界** | **20** | 故障注入：非 JSON、目录外动作、证据缺失、L2 伪装 L1、超时反查、审批超时、熔断、步数上限、**规程驱动判定**、**真实超时链路** |
| **执行链路 · API** | **15** | 13 个执行端点 + `/api/tools` 兼容回归 + `/api/manager/analyze` 旧链路回归 |

### 执行链路验证

```bash
# 端到端 10 步验证（零 Key 可跑）
python scripts/verify_execution.py

# 坏世界故障注入
pytest tests/test_execution_failure.py -v

# API 层回归
pytest tests/test_execution_api.py -v
```

实测关键结论：

- **L1 自动执行**：`inventory_low` / `P-101` → `create_todo` → `succeeded`，回执 `TODO-3`
- **幂等生效**：同一对象重复触发返回 `duplicate=true`，`task_no` 相同，无重复副作用
- **证据闸门**：`P-NOT-EXIST` → `rejected_insufficient_evidence`；`P-102`（库存充足）同样被拒
- **风险等级服务端裁定**：模型对 `mark_order_compensated` 自报 L1，服务端强制升为 L2 → `awaiting_approval`
- **超时不盲重试**：注入超时但外部已创建工单，`lookup_by_receipt` 反查命中 → 按成功处理，不重复建单
- **核销未通过转人工**：`reconciled_bad` 生成 `FollowupTask`，不自动重试原动作
- **阈值可运营调整**：同一笔订单（逾期 6 天、6000 元），把严重线 5→10 天、赔付线 5000→10 万后，严重度从 0.65 归零，决策由 L2 赔付降为 L1 建单，代码未改一行
- **真实超时链路**：工具卡住超过 `TOOL_CALL_TIMEOUT` → 步级审计留下 `unknown` → 反查命中 → 按成功归档，全程不重复执行

### 总控 Agent 演示问题

> 请分析本月企业经营情况，结合财务、物流、运营三个模块，找出最需要解决的三个问题并给出建议

返回：意图识别 → 路由三个 Agent → 各节点执行日志 → 结构化汇总 → 优先问题清单，完整过程可在前端「AI 助手」页可视化展示。

## 目录结构

```
enterprise-ai-agent/
├── backend/
│   ├── main.py            # 应用入口
│   ├── config.py          # 全局配置（含执行化参数）
│   ├── database.py        # 会话与基类
│   ├── api/               # 路由（含 rag.py / execution.py）
│   ├── models/            # ORM 模型（9 张分析表 + 6 张执行账本表）
│   ├── schemas/           # Pydantic 契约（含 rag.py / execution.py）
│   ├── services/          # 业务计算与数据访问（确定性层）
│   │   ├── execution_service.py  # 状态机、幂等键、熔断
│   │   └── reconcile_service.py  # 核销回查与跟进任务
│   ├── agents/            # 4 个分析 Agent + 执行链路
│   │   ├── executor_agent.py          # ActionDecider（四道校验）+ Executor
│   │   └── execution_orchestrator.py  # 触发 → 取证 → 决策 → 闸门 → 执行
│   └── core/              # LLM 封装、工具注册（ToolSpec 风险规格）、RAG
│       ├── tool_registry.py  # L0/L1/L2 风险元数据 + 参数模型
│       ├── tool_impls.py     # 10 个跨域工具 + lookup_by_receipt
│       └── task_catalog.py   # 3 类任务定义（证据/白名单/禁止项/核销）
├── workflows/n8n/         # 3 条自动化工作流
├── frontend/              # React Dashboard（7 页面，含执行台）
├── scripts/
│   ├── seed_data.py       # 模拟数据 + 7 条经营规程
│   ├── verify_execution.py # 执行链路端到端 10 步验证（零 Key）
│   ├── verify_real_llm.py # LLM 端到端验证（mock/真实双模式）
│   └── test_hallucination.py # 幻觉陷阱测试
├── docs/                  # 架构/API/执行链路/测试报告/面试QA/规划
├── tests/                 # pytest（92 用例）
├── requirements.txt
├── .env.example
└── README.md
```

## 执行化配置

`.env` 新增参数（均有安全默认值）：

| 参数 | 默认 | 作用 |
| --- | --- | --- |
| `EXECUTION_ENABLED` | `true` | 执行链路总开关 |
| `MAX_STEPS_PER_TASK` | `6` | 单任务最大步数，防无限取证 |
| `APPROVAL_TTL_MINUTES` | `120` | L2 审批超时自动放弃 |
| `CIRCUIT_BREAKER_THRESHOLD` | `3` | 连续失败几次熔断 |
| `CIRCUIT_BREAKER_COOLDOWN_MINUTES` | `30` | 熔断冷却时长 |
| `RECONCILE_AFTER_HOURS` | `24` | 执行后多久核销回查 |
| `TOOL_CALL_TIMEOUT` | `10.0` | 工具超时阈值（触发不确定态） |

## 真实 LLM 与幻觉防护

- `backend/core/llm_service.py` 已支持 OpenAI / 兼容接口，结构化输出带「修复重试」；
- `scripts/verify_real_llm.py` 用环境变量切换 mock/真实模型，不修改 `.env`；
- `scripts/test_hallucination.py` 提供 3 个幻觉陷阱（空数据/不存在实体/提示注入）；
- 实测报告与切换方式见 [docs/REAL_LLM_TEST_REPORT.md](docs/REAL_LLM_TEST_REPORT.md)。
