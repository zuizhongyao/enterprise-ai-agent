# 项目文档索引

本目录包含 Enterprise AI Agent 项目的完整交付文档。

| 文档 | 内容 | 适用场景 |
| --- | --- | --- |
| `ARCHITECTURE.md` | 系统架构、分层设计、LangGraph 流程、数据库 ER 图、数据流、部署架构 | 技术面试讲架构 |
| `API.md` | 全部 API 接口、参数、响应格式、演示问题 | 接口对接/面试 |
| `TEST_REPORT.md` | 55 个测试用例分布、量化报告（实测数据） | 证明工程质量 |
| `DEMO_SCRIPT.md` | 5 分钟演示视频分镜脚本 | 录制演示 |
| `INTERVIEW_QA.md` | 30 个技术面试问答 | 面试准备 |
| `../DEPLOY_LINUX.md` | Linux 一键部署 + 容器命名规范 + 运维手册 | 部署到虚拟机 |

## 快速导航

- **想了解项目全貌** → 项目根目录 `README.md`
- **想部署** → `DEPLOY_LINUX.md`（容器命名规范在第三章）
- **想准备面试** → `INTERVIEW_QA.md`（30 题）+ `ARCHITECTURE.md`（架构图）
- **想录演示** → `DEMO_SCRIPT.md`
- **想证明测试能力** → `TEST_REPORT.md`

## 交付物清单（对应 playbook 阶段四）

- [x] 项目介绍（README）
- [x] 业务需求分析（README + ARCHITECTURE）
- [x] 系统架构图（ARCHITECTURE，含 Mermaid）
- [x] 数据库 ER 图（ARCHITECTURE，Mermaid erDiagram）
- [x] API 接口文档（API.md）
- [x] Agent 工作流程图（ARCHITECTURE，Mermaid flowchart）
- [x] n8n 工作流定义（`workflows/n8n/`，JSON + README）
- [x] 部署文档（DEPLOY_LINUX.md）
- [x] 测试报告（TEST_REPORT.md）
- [x] 演示脚本（DEMO_SCRIPT.md）
- [x] 面试问答（INTERVIEW_QA.md）
