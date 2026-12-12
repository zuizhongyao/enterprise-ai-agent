import React, { useEffect, useState } from 'react'
import {
  Layout, Menu, Card, Row, Col, Statistic, Table, Tag, Button, Input,
  InputNumber, Spin, Timeline, Collapse, message, Typography, Space, Empty, Descriptions,
} from 'antd'
import {
  DashboardOutlined, DollarOutlined, TruckOutlined, TeamOutlined,
  RobotOutlined, ApiOutlined, CheckCircleFilled, ClockCircleOutlined,
  BookOutlined, ReloadOutlined, LinkOutlined, ThunderboltOutlined,
} from '@ant-design/icons'
import { api } from './api'

const { Header, Sider, Content } = Layout
const { Title, Paragraph, Text } = Typography
const { TextArea } = Input
const { Panel } = Collapse

// ============ 页面 1：经营总览 ============
function OverviewPage({ onNavigate }) {
  const [stats, setStats] = useState({ finance: null, logistics: null, ops: null })
  const [health, setHealth] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    Promise.allSettled([
      api.health(), api.financeRecords(), api.logisticsOrders(), api.operationsSummary(),
    ]).then(([h, f, l, o]) => {
      setHealth(h.status === 'fulfilled' ? h.value.data : null)
      if (f.status === 'fulfilled') {
        const rows = f.value.data.data || []
        const revenue = rows.filter(r => r.type === 'income').reduce((s, r) => s + r.amount, 0)
        const profit = rows.reduce((s, r) => s + (r.type === 'income' ? r.amount : -r.amount), 0)
        setStats(s => ({ ...s, finance: { revenue, profit } }))
      }
      if (l.status === 'fulfilled') setStats(s => ({ ...s, logistics: l.value.data.data }))
      if (o.status === 'fulfilled') setStats(s => ({ ...s, ops: o.value.data.data }))
      setLoading(false)
    })
  }, [])

  return (
    <div>
      <Title level={3}>经营总览</Title>
      <Paragraph type="secondary">财务 · 物流 · 运营 核心指标一览（数据来源：模拟 ERP）</Paragraph>
      <Spin spinning={loading}>
        <Row gutter={[16, 16]}>
          <Col xs={24} sm={12} lg={6}>
            <Card hoverable onClick={() => onNavigate('finance')}>
              <Statistic title="本期收入" value={stats.finance?.revenue || 0} prefix="¥" precision={0} />
            </Card>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <Card hoverable onClick={() => onNavigate('finance')}>
              <Statistic title="本期利润" value={stats.finance?.profit || 0} prefix="¥" precision={0} styles={{ content: { color: '#cf1322' } }} />
            </Card>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <Card hoverable onClick={() => onNavigate('logistics')}>
              <Statistic title="订单总数" value={stats.logistics?.length || 0} suffix="单" />
            </Card>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <Card hoverable onClick={() => onNavigate('operations')}>
              <Statistic title="任务完成率" value={stats.ops?.completion_rate || 0} suffix="%" />
            </Card>
          </Col>
        </Row>
        <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
          <Col span={24}>
            <Card title="系统状态">
              <Descriptions column={{ xs: 1, sm: 2 }} size="small">
                <Descriptions.Item label="服务状态">
                  <Tag color={health?.status === 'ok' ? 'success' : 'warning'}>{health?.status || 'unknown'}</Tag>
                </Descriptions.Item>
                <Descriptions.Item label="数据库">
                  <Tag color={health?.database === 'connected' ? 'success' : 'error'}>{health?.database || '-'}</Tag>
                </Descriptions.Item>
                <Descriptions.Item label="LLM 模式">{health?.llm_provider || '-'}</Descriptions.Item>
                <Descriptions.Item label="版本">v{health?.version || '-'}</Descriptions.Item>
              </Descriptions>
            </Card>
          </Col>
        </Row>
      </Spin>
    </div>
  )
}

// ============ 页面 2：财务管理 ============
function FinancePage() {
  const [records, setRecords] = useState([])
  const [analysis, setAnalysis] = useState(null)
  const [loading, setLoading] = useState(false)

  const load = () => api.financeRecords().then(r => setRecords(r.data.data || []))
  useEffect(() => { load() }, [])

  const runAnalysis = async () => {
    setLoading(true)
    try {
      const r = await api.financeAnalyze('分析本月财务情况')
      setAnalysis(r.data.data)
      message.success('财务分析完成，报告已保存')
    } catch (e) { message.error('分析失败：' + e.message) }
    finally { setLoading(false) }
  }

  const columns = [
    { title: '日期', dataIndex: 'date', key: 'date', width: 120 },
    { title: '类别', dataIndex: 'category', key: 'category' },
    { title: '金额', dataIndex: 'amount', key: 'amount', render: v => `¥${v.toLocaleString()}` },
    { title: '类型', dataIndex: 'type', key: 'type', render: v => <Tag color={v === 'income' ? 'green' : 'red'}>{v === 'income' ? '收入' : '支出'}</Tag> },
    { title: '说明', dataIndex: 'description', key: 'description' },
  ]

  return (
    <div>
      <Title level={3}>财务管理</Title>
      <Space style={{ marginBottom: 16 }}>
        <Button type="primary" icon={<RobotOutlined />} onClick={runAnalysis} loading={loading}>AI 分析本月财务</Button>
      </Space>
      {analysis && (
        <Card title="AI 财务分析" style={{ marginBottom: 16 }}>
          <Paragraph>{analysis.ai_analysis.summary}</Paragraph>
          <Row gutter={16}>
            <Col span={12}><Text strong>风险：</Text><ul>{analysis.ai_analysis.risks.map((x, i) => <li key={i}>{x}</li>)}</ul></Col>
            <Col span={12}><Text strong>建议：</Text><ul>{analysis.ai_analysis.suggestions.map((x, i) => <li key={i}>{x}</li>)}</ul></Col>
          </Row>
          <Descriptions size="small" bordered column={3} style={{ marginTop: 12 }}>
            <Descriptions.Item label="收入">¥{analysis.metrics.revenue.toLocaleString()}</Descriptions.Item>
            <Descriptions.Item label="支出">¥{analysis.metrics.expense.toLocaleString()}</Descriptions.Item>
            <Descriptions.Item label="利润">¥{analysis.metrics.profit.toLocaleString()}</Descriptions.Item>
          </Descriptions>
        </Card>
      )}
      <Card title={`财务记录（${records.length} 条）`}>
        <Table dataSource={records} columns={columns} rowKey="id" size="small" pagination={{ pageSize: 10 }} />
      </Card>
    </div>
  )
}

// ============ 页面 3：物流管理 ============
function LogisticsPage() {
  const [orders, setOrders] = useState([])
  const [delayed, setDelayed] = useState([])
  const [lowStock, setLowStock] = useState([])
  const [analysis, setAnalysis] = useState(null)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    Promise.allSettled([api.logisticsOrders(), api.logisticsDelayed(), api.logisticsLowStock()])
      .then(([o, d, s]) => {
        if (o.status === 'fulfilled') setOrders(o.value.data.data || [])
        if (d.status === 'fulfilled') setDelayed(d.value.data.data || [])
        if (s.status === 'fulfilled') setLowStock(s.value.data.data || [])
      })
  }, [])

  const runAnalysis = async () => {
    setLoading(true)
    try {
      const r = await api.logisticsAnalyze('检测物流异常')
      setAnalysis(r.data.data)
      message.success(`异常检测完成，新建 ${r.data.data.tickets_created} 个工单`)
    } catch (e) { message.error('检测失败：' + e.message) }
    finally { setLoading(false) }
  }

  const statusColor = { delayed: 'red', in_transit: 'blue', delivered: 'green', pending: 'default' }

  return (
    <div>
      <Title level={3}>物流管理</Title>
      <Space style={{ marginBottom: 16 }}>
        <Button type="primary" danger icon={<TruckOutlined />} onClick={runAnalysis} loading={loading}>AI 异常检测 + 自动建工单</Button>
        <Tag color="red">延迟 {delayed.length}</Tag>
        <Tag color="orange">低库存 {lowStock.length}</Tag>
      </Space>
      {analysis && (
        <Card title="AI 物流分析" style={{ marginBottom: 16 }}>
          <Paragraph>{analysis.ai_analysis.summary}</Paragraph>
          <ul>{analysis.ai_analysis.suggestions.map((x, i) => <li key={i}>{x}</li>)}</ul>
          <Text type="secondary">幂等验证：本次新建工单 {analysis.tickets_created} 个（重复检测不会重复创建）</Text>
        </Card>
      )}
      <Row gutter={16}>
        <Col xs={24} lg={14}>
          <Card title={`订单（${orders.length}）`}>
            <Table size="small" pagination={false} dataSource={orders} rowKey="order_no"
              columns={[
                { title: '订单号', dataIndex: 'order_no' },
                { title: '金额', dataIndex: 'amount', render: v => `¥${v}` },
                { title: '状态', dataIndex: 'status', render: v => <Tag color={statusColor[v]}>{v}</Tag> },
              ]} />
          </Card>
        </Col>
        <Col xs={24} lg={10}>
          <Card title="低库存预警">
            {lowStock.length === 0 ? <Empty /> : (
              <Table size="small" pagination={false} dataSource={lowStock} rowKey="product_id"
                columns={[
                  { title: '商品', dataIndex: 'product_name' },
                  { title: '现有', dataIndex: 'quantity' },
                  { title: '安全线', dataIndex: 'safety_stock' },
                ]} />
            )}
          </Card>
        </Col>
      </Row>
    </div>
  )
}

// ============ 页面 4：运营管理 ============
function OperationsPage() {
  const [summary, setSummary] = useState(null)
  const [depts, setDepts] = useState([])
  const [analysis, setAnalysis] = useState(null)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    Promise.allSettled([api.operationsSummary(), api.operationsDepartments()]).then(([s, d]) => {
      if (s.status === 'fulfilled') setSummary(s.value.data.data)
      if (d.status === 'fulfilled') setDepts(d.value.data.data || [])
    })
  }, [])

  const runAnalysis = async () => {
    setLoading(true)
    try {
      const r = await api.operationsAnalyze('生成部门运营日报')
      setAnalysis(r.data.data)
      message.success('运营日报生成完成')
    } catch (e) { message.error('生成失败：' + e.message) }
    finally { setLoading(false) }
  }

  return (
    <div>
      <Title level={3}>运营管理</Title>
      <Space style={{ marginBottom: 16 }}>
        <Button type="primary" icon={<TeamOutlined />} onClick={runAnalysis} loading={loading}>AI 生成部门日报</Button>
      </Space>
      <Row gutter={[16, 16]}>
        <Col xs={24} lg={8}>
          <Card>
            <Statistic title="任务总数" value={summary?.total_tasks || 0} />
            <Statistic title="已完成" value={summary?.completed_tasks || 0} style={{ marginTop: 16 }} />
            <Statistic title="延期任务" value={summary?.overdue_tasks || 0} styles={{ content: { color: '#cf1322' } }} style={{ marginTop: 16 }} />
          </Card>
        </Col>
        <Col xs={24} lg={16}>
          <Card title="部门完成率">
            <Table size="small" pagination={false} dataSource={depts} rowKey="department"
              columns={[
                { title: '部门', dataIndex: 'department' },
                { title: '任务数', dataIndex: 'total' },
                { title: '已完成', dataIndex: 'completed' },
                { title: '延期', dataIndex: 'overdue', render: v => <Tag color={v > 0 ? 'red' : 'green'}>{v}</Tag> },
                { title: '完成率', dataIndex: 'completion_rate', render: v => `${v}%` },
              ]} />
          </Card>
        </Col>
      </Row>
      {analysis && (
        <Card title="AI 运营日报" style={{ marginTop: 16 }}>
          <Paragraph>{analysis.ai_analysis.summary}</Paragraph>
          <ul>{analysis.ai_analysis.risks.map((x, i) => <li key={i}>{x}</li>)}</ul>
        </Card>
      )}
    </div>
  )
}

// ============ 页面 5：AI 助手（核心展示：执行过程可视化） ============
function AssistantPage() {
  const [question, setQuestion] = useState('请分析本月企业经营情况，结合财务、物流、运营三个模块，找出最需要解决的三个问题并给出建议')
  const [loading, setLoading] = useState(false)
  const [report, setReport] = useState(null)
  const [logs, setLogs] = useState([])

  const run = async () => {
    if (!question.trim()) return message.warning('请输入问题')
    setLoading(true); setReport(null); setLogs([])
    try {
      const r = await api.managerAnalyze(question)
      const d = r.data.data
      setReport(d)
      setLogs(d.raw_data?.node_logs || [])
      message.success('总控 Agent 分析完成')
    } catch (e) { message.error('分析失败：' + e.message) }
    finally { setLoading(false) }
  }

  const nodeIcon = <CheckCircleFilled style={{ color: '#52c41a' }} />

  return (
    <div>
      <Title level={3}>AI 助手 · 总控 Agent</Title>
      <Paragraph type="secondary">不只是聊天窗口——展示 Agent 的意图识别、任务规划、工具调用和结果汇总全过程</Paragraph>
      <Card>
        <TextArea rows={3} value={question} onChange={e => setQuestion(e.target.value)} placeholder="输入经营分析问题..." />
        <Button type="primary" icon={<RobotOutlined />} onClick={run} loading={loading} style={{ marginTop: 12 }}>开始分析</Button>
      </Card>

      {loading && <Card style={{ marginTop: 16 }}><Spin tip="Agent 正在编排执行..." /></Card>}

      {report && (
        <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
          <Col xs={24} lg={10}>
            <Card title={<Space><ApiOutlined />执行过程</Space>}>
              <Timeline items={[
                { color: 'blue', children: <div><Text strong>意图识别</Text><div>{report.plan.intent}</div><Text type="secondary">{report.plan.reasoning}</Text></div> },
                { color: 'blue', children: <div><Text strong>任务规划</Text><div>{report.plan.agents_to_call.map(a => <Tag key={a} color="processing">{a}</Tag>)}</div></div> },
                ...logs.filter(l => l.node !== 'plan').map(l => ({
                  color: 'green',
                  children: <div><Text strong>{nodeIcon} {l.node} Agent</Text><div><Text type="secondary">{l.detail}</Text></div></div>,
                })),
                { color: 'green', children: <div><Text strong>{nodeIcon} 综合报告生成</Text></div> },
              ]} />
            </Card>
          </Col>
          <Col xs={24} lg={14}>
            <Card title="综合经营分析报告">
              <Paragraph>{report.ai_summary.summary}</Paragraph>
              <Title level={5}>最需要解决的三个问题</Title>
              <ol>{report.top_issues.map((x, i) => <li key={i} style={{ marginBottom: 6 }}>{x}</li>)}</ol>
              <Collapse ghost>
                <Panel header="查看各模块结构化原始数据" key="raw">
                  <pre style={{ fontSize: 11, maxHeight: 260, overflow: 'auto' }}>
                    {JSON.stringify({
                      finance: report.finance?.metrics,
                      logistics: { orders: report.logistics?.total_orders, delayed: report.logistics?.delayed_orders?.length },
                      operations: { tasks: report.operations?.total_tasks, rate: report.operations?.completion_rate },
                    }, null, 2)}
                  </pre>
                </Panel>
              </Collapse>
            </Card>
          </Col>
        </Row>
      )}
    </div>
  )
}

// ============ 页面 6：知识问答（RAG） ============
function KnowledgePage() {
  const [question, setQuestion] = useState('总控 Agent 是如何做路由的？')
  const [topK, setTopK] = useState(3)
  const [answer, setAnswer] = useState(null)
  const [loading, setLoading] = useState(false)

  const ask = async () => {
    if (!question.trim()) return message.warning('请输入问题')
    setLoading(true); setAnswer(null)
    try {
      const r = await api.ragAsk(question, topK)
      setAnswer(r.data.data)
    } catch (e) { message.error('检索失败：' + e.message) }
    finally { setLoading(false) }
  }

  const reindex = async () => {
    setLoading(true)
    try {
      const r = await api.ragReindex()
      message.success(`索引已重建，共 ${r.data.data.chunks} 个片段`)
    } catch (e) { message.error('重建失败：' + e.message) }
    finally { setLoading(false) }
  }

  return (
    <div>
      <Title level={3}>知识问答 · RAG</Title>
      <Paragraph type="secondary">检索项目文档后生成回答，每条结果附原文来源与相似度分数，可追溯不编造</Paragraph>
      <Card>
        <TextArea rows={2} value={question} onChange={e => setQuestion(e.target.value)} placeholder="针对项目文档提问..." />
        <Space style={{ marginTop: 12 }} wrap>
          <Button type="primary" icon={<BookOutlined />} onClick={ask} loading={loading}>检索并回答</Button>
          <Button icon={<ReloadOutlined />} onClick={reindex} loading={loading}>重建索引</Button>
          <span>检索片段数：</span>
          <InputNumber min={1} max={10} value={topK} onChange={v => setTopK(v || 3)} style={{ width: 80 }} />
        </Space>
      </Card>

      {answer && (
        <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
          <Col xs={24} lg={10}>
            <Card title={<Space><LinkOutlined />引用来源（{answer.sources.length}）</Space>}>
              {answer.sources.length === 0 ? <Empty description="无可引用来源" /> : (
                <Collapse>
                  {answer.sources.map((s, i) => (
                    <Panel header={<Space><Tag color="blue">{s.source}</Tag><Text type="secondary">相似度 {s.score}</Text></Space>} key={i}>
                      <Paragraph style={{ fontSize: 12, whiteSpace: 'pre-wrap' }}>{s.text}</Paragraph>
                    </Panel>
                  ))}
                </Collapse>
              )}
            </Card>
          </Col>
          <Col xs={24} lg={14}>
            <Card title={<Space><RobotOutlined />回答 <Tag>{answer.provider} 模式</Tag></Space>}>
              <Paragraph>{answer.answer}</Paragraph>
              <Text type="secondary">回答基于左侧文档片段生成，未检索到内容时不会编造。</Text>
            </Card>
          </Col>
        </Row>
      )}
    </div>
  )
}

// ============ 页面 7：执行台（事件驱动的任务执行） ============
const STATUS_META = {
  pending_decision: { text: '待决策', color: 'default' },
  awaiting_approval: { text: '待人工确认', color: 'orange' },
  executing: { text: '执行中', color: 'processing' },
  succeeded: { text: '执行成功', color: 'green' },
  failed: { text: '执行失败', color: 'red' },
  compensating: { text: '补偿中', color: 'orange' },
  rolled_back: { text: '已回滚', color: 'default' },
  needs_human: { text: '需人工接手', color: 'red' },
  reconciling: { text: '核销中', color: 'processing' },
  reconciled_ok: { text: '核销通过', color: 'green' },
  reconciled_bad: { text: '核销未通过', color: 'volcano' },
  rejected_insufficient_evidence: { text: '证据不足·拒绝', color: 'default' },
  rejected_illegal_action: { text: '越权动作·拒绝', color: 'red' },
  rejected_by_human: { text: '人工拒绝', color: 'default' },
  expired: { text: '审批超时·放弃', color: 'default' },
}

function StatusTag({ status }) {
  const m = STATUS_META[status] || { text: status, color: 'default' }
  return <Tag color={m.color}>{m.text}</Tag>
}

function ExecutionPage() {
  const [tasks, setTasks] = useState([])
  const [pending, setPending] = useState([])
  const [followups, setFollowups] = useState([])
  const [health, setHealth] = useState([])
  const [caps, setCaps] = useState(null)
  const [detail, setDetail] = useState(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [triggerRef, setTriggerRef] = useState('ORD-2026-005')
  const [triggerType, setTriggerType] = useState('order_delayed')

  const load = () => {
    setLoading(true)
    Promise.allSettled([
      api.execTasks({ limit: 50 }),
      api.execPending(),
      api.execFollowups({ status: 'open' }),
      api.execHealth(),
      api.execCapabilities(),
    ]).then(([t, p, f, h, c]) => {
      if (t.status === 'fulfilled') setTasks(t.value.data.data || [])
      if (p.status === 'fulfilled') setPending(p.value.data.data || [])
      if (f.status === 'fulfilled') setFollowups(f.value.data.data || [])
      if (h.status === 'fulfilled') setHealth(h.value.data.data || [])
      if (c.status === 'fulfilled') setCaps(c.value.data.data || null)
      setLoading(false)
    })
  }
  useEffect(load, [])

  const act = async (fn, okMsg) => {
    setBusy(true)
    try {
      const r = await fn()
      message.success(r?.data?.message || okMsg)
      load()
    } catch (e) {
      message.error(e?.response?.data?.detail || '操作失败')
    } finally {
      setBusy(false)
    }
  }

  const openDetail = async (taskNo) => {
    const r = await api.execTaskDetail(taskNo)
    setDetail(r.data.data)
  }

  const taskColumns = [
    { title: '任务号', dataIndex: 'task_no', key: 'task_no', width: 175,
      render: (v) => <a onClick={() => openDetail(v)}>{v}</a> },
    { title: '任务类型', dataIndex: 'task_type_name', key: 'type', width: 130 },
    { title: '对象', dataIndex: 'trigger_ref', key: 'ref', width: 130 },
    { title: 'AI 动作', dataIndex: 'decided_action', key: 'action', width: 175,
      render: (v, r) => v ? <Space size={4}><Text code>{v}</Text>
        <Tag color={r.risk_level === 'L2' ? 'red' : r.risk_level === 'L1' ? 'blue' : 'default'}>{r.risk_level}</Tag></Space> : '-' },
    { title: '状态', dataIndex: 'status', key: 'status', width: 145, render: (v) => <StatusTag status={v} /> },
    { title: '外部回执', dataIndex: 'external_receipt', key: 'receipt', width: 130,
      render: (v) => v ? <Text type="secondary" style={{ fontSize: 12 }}>{JSON.parse(v || '{}').receipt || '-'}</Text> : '-' },
    { title: '创建时间', dataIndex: 'created_at', key: 'created', width: 160,
      render: (v) => <Text type="secondary" style={{ fontSize: 12 }}>{v?.slice(0, 19)}</Text> },
  ]

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}><Card size="small"><Statistic title="账本任务" value={tasks.length} /></Card></Col>
        <Col span={6}><Card size="small"><Statistic title="待人工确认" value={pending.length}
          valueStyle={{ color: pending.length ? '#fa8c16' : undefined }} /></Card></Col>
        <Col span={6}><Card size="small"><Statistic title="跟进任务（核销未通过）" value={followups.length}
          valueStyle={{ color: followups.length ? '#cf1322' : undefined }} /></Card></Col>
        <Col span={6}><Card size="small"><Statistic title="熔断中类型"
          value={health.filter(h => h.circuit_open).length} /></Card></Col>
      </Row>

      <Card
        size="small"
        title="事件触发（模拟 n8n / Webhook 推送）"
        style={{ marginBottom: 16 }}
        extra={<Space>
          <Input value={triggerRef} onChange={e => setTriggerRef(e.target.value)}
            style={{ width: 170 }} placeholder="业务主键" />
          <Button type="primary" loading={busy}
            onClick={() => act(() => api.execTrigger({
              task_type: triggerType, trigger_ref: triggerRef, source: 'console',
            }), '已触发')}>触发单条</Button>
          <Button loading={busy}
            onClick={() => act(() => api.execScan(), '巡检完成')}>全量巡检</Button>
          <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
        </Space>}
      >
        <Space wrap size={8} style={{ marginBottom: 8 }}>
          <Text type="secondary">任务类型：</Text>
          {(caps?.task_types || []).map(t => (
            <Tag.CheckableTag key={t.task_type} checked={triggerType === t.task_type}
              onChange={() => setTriggerType(t.task_type)}>
              {t.display_name}
            </Tag.CheckableTag>
          ))}
        </Space>
        {caps && (
          <Collapse ghost size="small">
            <Panel header="查看 AI 的可行动边界（任务目录 + 工具风险分级）" key="caps">
              {caps.task_types.map(t => (
                <div key={t.task_type} style={{ marginBottom: 10 }}>
                  <Text strong>{t.display_name}</Text>
                  <Text type="secondary"> · 必需证据 {t.required_evidence.join(' / ')}</Text>
                  <div style={{ marginTop: 4 }}>
                    {t.allowed_actions.map(a => (
                      <Tag key={a.action}
                        color={a.risk_level === 'L2' ? 'red' : a.risk_level === 'L1' ? 'blue' : 'default'}
                        style={{ marginBottom: 4 }}>
                        {a.action} · {a.risk_level}
                      </Tag>
                    ))}
                  </div>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    显式禁止：{t.forbidden_actions.join('、') || '无'}
                  </Text>
                </div>
              ))}
              <div style={{ marginTop: 8 }}>
                <Text strong>闸门定义：</Text>
                {Object.entries(caps.gates).map(([k, v]) => (
                  <div key={k}><Text code>{k}</Text> <Text type="secondary">{v}</Text></div>
                ))}
              </div>
            </Panel>
          </Collapse>
        )}
      </Card>

      {pending.length > 0 && (
        <Card size="small" title={<Space>待人工确认队列<Tag color="orange">{pending.length}</Tag>
          <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>
            L2 不可逆动作停在这里，超时自动放弃
          </Text></Space>} style={{ marginBottom: 16 }}>
          {pending.map(p => (
            <Card key={p.task_no} size="small" type="inner" style={{ marginBottom: 8 }}
              title={<Space wrap size={6}><Text code>{p.task_no}</Text>
                <Tag color="red">{p.risk_level}</Tag>
                <Text type="secondary">对象 {p.trigger_ref}</Text></Space>}
              extra={<Space>
                <Button size="small" type="primary" loading={busy}
                  onClick={() => act(() => api.execApprove(p.task_no, '人工审批'), '已批准并执行')}>批准执行</Button>
                <Button size="small" danger loading={busy}
                  onClick={() => act(() => api.execReject(p.task_no, '人工审批', '不符合处理标准'), '已拒绝')}>拒绝</Button>
              </Space>}>
              <Paragraph style={{ marginBottom: 4 }}>
                <Text strong>拟执行动作：</Text><Text code>{p.decided_action}</Text>
              </Paragraph>
              <Paragraph style={{ marginBottom: 4 }}>
                <Text strong>AI 理由：</Text>{p.rationale}
              </Paragraph>
              <Text type="secondary" style={{ fontSize: 12 }}>
                审批截止 {p.approve_deadline?.slice(0, 19)} · 证据可查（任务详情内）
              </Text>
            </Card>
          ))}
        </Card>
      )}

      <Card size="small" title="任务账本（点任务号看全链路）" style={{ marginBottom: 16 }}>
        <Table size="small" loading={loading} rowKey="task_no" columns={taskColumns}
          dataSource={tasks} pagination={{ pageSize: 10, size: 'small' }} scroll={{ x: 1050 }} />
      </Card>

      {followups.length > 0 && (
        <Card size="small" title={<Space>跟进任务<Tag color="volcano">{followups.length}</Tag>
          <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>
            核销发现「动作做了但问题没解决」时生成，交人工而非自动重试
          </Text></Space>}>
          <Table size="small" rowKey="id" pagination={false} dataSource={followups}
            scroll={{ x: 980 }}
            columns={[
              { title: '#', dataIndex: 'id', width: 50 },
              { title: '标题', dataIndex: 'title', width: 340, ellipsis: true },
              { title: '关联对象', dataIndex: 'trigger_ref', width: 130 },
              { title: '负责人', dataIndex: 'assignee', width: 110 },
              { title: '优先级', dataIndex: 'priority', width: 90,
                render: v => <Tag color={v === 'high' ? 'red' : 'default'}>{v}</Tag> },
              { title: '来源任务', dataIndex: 'source_task_no', width: 180,
                render: (v) => <a onClick={() => openDetail(v)}>{v}</a> },
            ]} />
        </Card>
      )}

      {detail && (
        <Card size="small" style={{ marginTop: 16 }}
          title={<Space><Text code>{detail.task_no}</Text><StatusTag status={detail.status} />
            <Text type="secondary">{detail.task_type_name}</Text></Space>}
          extra={<Button size="small" onClick={() => setDetail(null)}>关闭</Button>}>
          <Row gutter={16}>
            <Col xs={24} lg={12}>
              <Descriptions size="small" column={1} bordered
                labelStyle={{ width: 96, whiteSpace: 'nowrap', verticalAlign: 'top' }}>
                <Descriptions.Item label="业务对象">{detail.trigger_ref}</Descriptions.Item>
                <Descriptions.Item label="AI 决策">{detail.decided_action || '-'}</Descriptions.Item>
                <Descriptions.Item label="风险等级">
                  <Tag color={detail.risk_level === 'L2' ? 'red' : 'blue'}>{detail.risk_level}</Tag>
                  <Text type="secondary" style={{ fontSize: 12 }}>（服务端按工具规格裁定）</Text>
                </Descriptions.Item>
                <Descriptions.Item label="决策理由">{detail.rationale || '-'}</Descriptions.Item>
                <Descriptions.Item label="外部回执">
                  <Text style={{ fontSize: 12 }}>{detail.external_receipt || '-'}</Text>
                </Descriptions.Item>
                <Descriptions.Item label="核销结果">
                  <Text style={{ fontSize: 12 }}>{detail.reconcile_result || '-'}</Text>
                </Descriptions.Item>
                {detail.approved_by && (
                  <Descriptions.Item label="批准人">{detail.approved_by}</Descriptions.Item>
                )}
              </Descriptions>
            </Col>
            <Col xs={24} lg={12}>
              <Text strong>证据（确定性计算结果，非模型生成）</Text>
              <pre className="evidence-json">{detail.evidence || '{}'}</pre>
            </Col>
          </Row>
          <div style={{ marginTop: 16 }}>
            <Text strong>执行全链路</Text>
            <Timeline style={{ marginTop: 12 }}>
              {detail.steps.map(s => (
                <Timeline.Item
                  key={s.step_no}
                  color={s.status === 'success' ? 'green' : s.status === 'failed' ? 'red' : 'gray'}>
                  <Space>
                    <Tag>{s.step_type}</Tag>
                    {s.tool_name && <Text code>{s.tool_name}</Text>}
                    <Text type="secondary">{s.status} · {s.duration_ms}ms</Text>
                  </Space>
                  {s.tool_result && s.step_type !== 'query' && (
                    <div><Text type="secondary" style={{ fontSize: 12 }}>
                      {String(s.tool_result).slice(0, 200)}
                    </Text></div>
                  )}
                  {s.error_message && (
                    <div><Text type="danger" style={{ fontSize: 12 }}>{s.error_message}</Text></div>
                  )}
                </Timeline.Item>
              ))}
            </Timeline>
            {detail.status === 'succeeded' && (
              <Button size="small" loading={busy}
                onClick={() => act(() => api.execReconcile(detail.task_no), '核销完成')}>
                立即核销（回查是否真解决）
              </Button>
            )}
          </div>
        </Card>
      )}
    </div>
  )
}

// ============ 主应用 ============
export default function App() {
  const [selected, setSelected] = useState('overview')
  const [collapsed, setCollapsed] = useState(false)

  const menuItems = [
    { key: 'overview', icon: <DashboardOutlined />, label: '经营总览' },
    { key: 'execution', icon: <ThunderboltOutlined />, label: '执行台' },
    { key: 'finance', icon: <DollarOutlined />, label: '财务管理' },
    { key: 'logistics', icon: <TruckOutlined />, label: '物流管理' },
    { key: 'operations', icon: <TeamOutlined />, label: '运营管理' },
    { key: 'assistant', icon: <RobotOutlined />, label: 'AI 助手' },
    { key: 'knowledge', icon: <BookOutlined />, label: '知识问答' },
  ]

  const pages = {
    overview: <OverviewPage onNavigate={setSelected} />,
    execution: <ExecutionPage />,
    finance: <FinancePage />,
    logistics: <LogisticsPage />,
    operations: <OperationsPage />,
    assistant: <AssistantPage />,
    knowledge: <KnowledgePage />,
  }

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider collapsible collapsed={collapsed} onCollapse={setCollapsed} theme="light">
        <div className="logo"><RobotOutlined /> {!collapsed && 'EAI Platform'}</div>
        <Menu mode="inline" selectedKeys={[selected]} items={menuItems} onClick={e => setSelected(e.key)} />
      </Sider>
      <Layout>
        <Header className="app-header">
          <Title level={4} style={{ margin: 0 }}>
            <Space><ClockCircleOutlined /> Enterprise AI Agent · 企业智能运营自动化平台</Space>
          </Title>
        </Header>
        <Content className="app-content">{pages[selected]}</Content>
      </Layout>
    </Layout>
  )
}
