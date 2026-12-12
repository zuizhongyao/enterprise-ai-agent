# n8n 自动化工作流

本目录存放可导入 n8n 的工作流 JSON 文件，对应 playbook 阶段三的三条自动化流程：

| 工作流文件 | 触发方式 | 执行动作 |
| --- | --- | --- |
| `finance-daily-report.json` | 每天 18:00 | 调用财务分析 → 生成报告 → 入库 |
| `logistics-alert.json` | 每 30 分钟 | 检测异常订单 → 有条件则创建工单 → 通知 |
| `operations-daily-report.json` | 每天 18:30 | 统计任务 → 生成部门日报 → 入库 |

## 导入方法

1. 浏览器打开 n8n：`http://<虚拟机IP>:15678`（部署脚本已关闭用户管理，内网免登录）
2. 右上角 **Import from File** → 选择对应 JSON 文件
3. 修改 HTTP Request 节点的 URL，把 `localhost:8000` 换成后端实际地址
   （n8n 与 backend 在 docker-compose 同一网络内，可用 `http://backend:8000`）
4. 激活工作流（Active 开关）

## 设计要点

- **幂等去重**：物流预警通过后端 `auto_create_tickets_for_delays()` 实现，同一订单同一原因的 open 工单只创建一次。
- **失败重试**：HTTP Request 节点配置了 retry。
- **条件分支**：物流工作流用 IF 节点判断是否存在延迟订单，避免无异常时的空通知。

> 这些 JSON 是 n8n 工作流的**结构定义模板**。导入后需在 n8n UI 中确认节点参数（尤其是后端地址），不同 n8n 版本字段可能略有差异。
