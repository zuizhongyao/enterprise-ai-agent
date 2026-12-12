import axios from 'axios'

const http = axios.create({ baseURL: '', timeout: 60000 })

export const api = {
  health: () => http.get('/api/health'),
  financeRecords: (params) => http.get('/api/finance/records', { params }),
  financeTrend: () => http.get('/api/finance/trend'),
  financeAnalyze: (question) =>
    http.post('/api/finance/analyze', null, { params: { question, save_report: true } }),
  logisticsOrders: () => http.get('/api/logistics/orders'),
  logisticsDelayed: () => http.get('/api/logistics/delayed'),
  logisticsLowStock: () => http.get('/api/logistics/low-stock'),
  logisticsAnalyze: (question) =>
    http.post('/api/logistics/analyze', null, { params: { question, save_report: true } }),
  operationsSummary: () => http.get('/api/operations/summary'),
  operationsDepartments: () => http.get('/api/operations/departments'),
  operationsAnalyze: (question) =>
    http.post('/api/operations/analyze', null, { params: { question, save_report: true } }),
  managerAnalyze: (question) =>
    http.post('/api/manager/analyze', null, { params: { question, save_report: true } }),
  ragAsk: (question, topK = 3) =>
    http.post('/api/rag/ask', { question, top_k: topK }),
  ragReindex: () => http.post('/api/rag/reindex'),
  agentLogs: (params) => http.get('/api/agent-logs', { params }),
  reports: (params) => http.get('/api/reports', { params }),

  // ---------- 执行链路 ----------
  execTaskTypes: () => http.get('/api/execution/task-types'),
  execCapabilities: () => http.get('/api/execution/capabilities'),
  execTrigger: (payload) => http.post('/api/execution/trigger', payload),
  execScan: (taskTypes) =>
    http.post('/api/execution/scan', null, {
      params: taskTypes ? { task_types: taskTypes } : {},
    }),
  execTasks: (params) => http.get('/api/execution/tasks', { params }),
  execTaskDetail: (taskNo) => http.get(`/api/execution/tasks/${taskNo}`),
  execPending: () => http.get('/api/execution/pending'),
  execApprove: (taskNo, approver) =>
    http.post(`/api/execution/tasks/${taskNo}/approve`, null, { params: { approver } }),
  execReject: (taskNo, approver, reason) =>
    http.post(`/api/execution/tasks/${taskNo}/reject`, null, {
      params: { approver, reason },
    }),
  execReconcile: (taskNo) =>
    http.post('/api/execution/reconcile', null, {
      params: taskNo ? { task_no: taskNo } : {},
    }),
  execFollowups: (params) => http.get('/api/execution/followups', { params }),
  execHealth: () => http.get('/api/execution/health'),
}
