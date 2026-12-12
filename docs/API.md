# API 接口文档

Base URL：`http://<host>:8000`，交互式文档：`/docs`，OpenAPI JSON：`/openapi.json`。

统一响应格式：

```json
{ "success": true, "message": "ok", "data": ... }
```

生产开启认证后需带 Header：`X-API-Token: <API_TOKEN>`。

## 系统

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 服务信息 |
| GET | `/api/health` | 健康检查（app/version/database/llm_provider） |
| GET | `/api/tools` | 已注册的 Agent 工具列表 |

## 财务

| 方法 | 路径 | 参数 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/finance/records` | start_date, end_date | 财务记录列表 |
| POST | `/api/finance/upload` | file (Excel) | 上传解析入库，返回 imported/errors |
| POST | `/api/finance/analyze` | question, start_date, end_date, save_report | **财务 Agent 分析** |
| GET | `/api/finance/trend` | - | 月度收支趋势 |

`POST /api/finance/analyze` 响应 data：

```json
{
  "metrics": {"revenue": 376000, "expense": 72500, "profit": 303500, "record_count": 6},
  "category_breakdown": {"销售收入": 376000, "物流成本": 18500},
  "ai_analysis": {"summary": "...", "risks": [], "suggestions": []}
}
```

## 物流

| 方法 | 路径 | 参数 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/logistics/orders` | - | 订单列表（含物流状态） |
| GET | `/api/logistics/delayed` | - | 延迟订单（规则检测） |
| GET | `/api/logistics/low-stock` | - | 低库存商品 |
| POST | `/api/logistics/analyze` | question, auto_create_tickets, save_report | **物流 Agent 分析 + 幂等建工单** |

## 运营

| 方法 | 路径 | 参数 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/operations/summary` | - | 总体任务统计 |
| GET | `/api/operations/departments` | - | 部门完成率 |
| POST | `/api/operations/analyze` | question, department, save_report | **运营 Agent 部门日报** |

## 总控（核心亮点）

| 方法 | 路径 | 参数 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/manager/analyze` | question, save_report | **总控 Agent：意图识别→路由→汇总** |

响应 data：

```json
{
  "question": "...",
  "plan": {"intent": "综合经营分析", "agents_to_call": ["finance","logistics","operations"], "reasoning": "..."},
  "finance": {...},
  "logistics": {...},
  "operations": {...},
  "ai_summary": {"summary": "...", "risks": [], "suggestions": []},
  "top_issues": ["[finance] ...", "[logistics] ...", "[operations] ..."],
  "raw_data": {"node_logs": [{"node":"plan","detail":"..."}], "errors": []}
}
```

演示问题：

> 请分析本月企业经营情况，结合财务、物流、运营三个模块，找出最需要解决的三个问题并给出建议

## RAG 知识问答

| 方法 | 路径 | 参数 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/rag/ask` | question, top_k (1-10) | 检索项目文档 → 带上下文问答 → 返回带来源的回答 |
| POST | `/api/rag/reindex` | - | 手动重建索引（文档变更后调用） |

响应 data：

```json
{
  "answer": "总控 Agent 用 LangGraph 的 StateGraph...",
  "sources": [
    {"source": "ARCHITECTURE.md#3", "text": "原文片段...", "score": 0.82}
  ],
  "provider": "mock"
}
```

- 真实模式用 OpenAI embeddings（`text-embedding-3-small`）+ LLM 生成回答；mock 模式用字符 n-gram 词频向量检索，回答直接引用命中原文片段，零 Key 可跑通且可核对。
- 索引存 `data/knowledge/index.npz`，文档 mtime 变化时自动重建；默认语料为 `docs/*.md`。
- 回答必须附 `sources` 和 `score`，便于人工核对，防止无来源编造。

## 可观测性

| 方法 | 路径 | 参数 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/agent-logs` | agent_name, limit | Agent 执行日志（工具调用/耗时/状态） |
| GET | `/api/reports` | report_type, limit | 报告历史 |
| GET | `/api/reports/{id}` | - | 报告详情 |

所有响应头包含 `X-Process-Time-Ms`（处理耗时）。
