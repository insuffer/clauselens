import type {
  AuthResponse,
  ContractDetail,
  ContractListResponse,
  DashboardData,
  ManualReviewItem,
  ManualReviewListResponse,
  NotificationItem,
  ReportItem,
  ReviewMode,
  ReviewResponse,
  RulesResponse,
  SearchResults,
  SettingsData,
  SettingsResponse,
  TaskListResponse,
  TemplateListResponse,
  User,
} from '../types'

export const API_BASE: string = (import.meta.env.VITE_API_BASE as string | undefined) || '/api'
const TOKEN_KEY = 'hengqi_token'
const USER_KEY = 'hengqi_user'

export class ApiError extends Error {
  status: number
  code?: string
  pages?: number[]
  detail?: unknown

  constructor(message: string, status: number, detail?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    if (detail && typeof detail === 'object') {
      const d = detail as { code?: string; pages?: number[] }
      this.code = d.code
      this.pages = d.pages
    }
  }
}

export const tokenStore = {
  get(): string | null {
    return localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY)
  },
  set(token: string, remember = true) {
    tokenStore.clear()
    ;(remember ? localStorage : sessionStorage).setItem(TOKEN_KEY, token)
  },
  clear() {
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(USER_KEY)
    sessionStorage.removeItem(TOKEN_KEY)
  },
}

function errorMessage(status: number, payload: unknown): string {
  if (payload && typeof payload === 'object' && 'detail' in payload) {
    const detail = (payload as { detail?: unknown }).detail
    if (typeof detail === 'string') return detail
    if (detail && typeof detail === 'object' && 'message' in detail) {
      return String((detail as { message?: unknown }).message)
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string }
      return first?.msg ? `请求参数有误：${first.msg}` : '请求参数有误，请检查后重试。'
    }
  }
  if (status === 401) return '登录状态已失效，请重新登录。'
  if (status === 404) return '请求的内容不存在或已被移除。'
  if (status === 413) return '文件超过大小限制。'
  if (status >= 500) return '服务暂时不可用，请稍后重试。'
  return '请求失败，请稍后重试。'
}

async function parseResponse<T>(res: Response): Promise<T> {
  if (res.ok) {
    if (res.status === 204) return undefined as T
    return (await res.json()) as T
  }
  let payload: unknown = null
  const text = await res.text()
  try {
    payload = text ? JSON.parse(text) : null
  } catch {
    payload = text
  }
  const message = errorMessage(res.status, payload)
  const detail = payload && typeof payload === 'object' && 'detail' in payload ? (payload as { detail: unknown }).detail : payload
  if (res.status === 401 && !res.url.includes('/auth/')) {
    window.dispatchEvent(new CustomEvent('hengqi:unauthorized'))
  }
  throw new ApiError(message, res.status, detail)
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers || {})
  const token = tokenStore.get()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, { ...options, headers })
  } catch {
    throw new ApiError('无法连接到审查服务，请确认后端服务已启动（默认 http://127.0.0.1:8000）。', 0)
  }
  return parseResponse<T>(res)
}

function jsonBody(value: unknown): string {
  return JSON.stringify(value)
}

export const api = {
  login(account: string, password: string): Promise<AuthResponse> {
    return request<AuthResponse>('/auth/login', {
      method: 'POST',
      body: jsonBody({ account, password }),
    })
  },
  sendCode(account: string): Promise<{ ok: boolean; message: string; demoCode?: string }> {
    return request('/auth/send-code', { method: 'POST', body: jsonBody({ account }) })
  },
  loginWithCode(account: string, code: string): Promise<AuthResponse> {
    return request<AuthResponse>('/auth/login-code', { method: 'POST', body: jsonBody({ account, code }) })
  },
  logout(): Promise<{ ok: boolean }> {
    return request('/auth/logout', { method: 'POST' })
  },
  me(): Promise<{ user: User }> {
    return request('/auth/me')
  },
  demoRequest(payload: { name: string; company?: string; phone?: string; email?: string; note?: string }): Promise<{ ok: boolean; message: string }> {
    return request('/auth/demo-request', { method: 'POST', body: jsonBody(payload) })
  },
  forgot(account: string): Promise<{ ok: boolean; message: string }> {
    return request('/auth/forgot', { method: 'POST', body: jsonBody({ account }) })
  },
  dashboard(): Promise<DashboardData> {
    return request('/dashboard')
  },
  contracts(params: { q?: string; risk?: string; status?: string } = {}): Promise<ContractListResponse> {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.risk && params.risk !== 'all') sp.set('risk', params.risk)
    if (params.status && params.status !== 'all') sp.set('status', params.status)
    const qs = sp.toString()
    return request(`/contracts${qs ? `?${qs}` : ''}`)
  },
  contract(id: string): Promise<ContractDetail> {
    return request(`/contracts/${encodeURIComponent(id)}`)
  },
  adoptSuggestion(contractId: string, suggestionId: string, adopted?: boolean): Promise<{ suggestion: unknown; contract: ContractDetail }> {
    return request(`/contracts/${encodeURIComponent(contractId)}/suggestions/${encodeURIComponent(suggestionId)}/adopt`, {
      method: 'POST',
      body: jsonBody(adopted === undefined ? {} : { adopted }),
    })
  },
  createReview(payload: { file?: File; text?: string; title?: string; counterparty?: string; type?: string; mode?: ReviewMode }): Promise<ReviewResponse> {
    const form = new FormData()
    form.append('mode', payload.mode || 'deterministic')
    if (payload.file) form.append('file', payload.file)
    if (payload.text !== undefined) form.append('text', payload.text)
    if (payload.title) form.append('title', payload.title)
    if (payload.counterparty) form.append('counterparty', payload.counterparty)
    if (payload.type) form.append('type', payload.type)
    return request<ReviewResponse>('/reviews', { method: 'POST', body: form })
  },
  tasks(params: { q?: string; status?: string; risk?: string } = {}): Promise<TaskListResponse> {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.status && params.status !== 'all') sp.set('status', params.status)
    if (params.risk && params.risk !== 'all') sp.set('risk', params.risk)
    const qs = sp.toString()
    return request(`/tasks${qs ? `?${qs}` : ''}`)
  },
  templates(): Promise<TemplateListResponse> {
    return request('/templates')
  },
  rules(): Promise<RulesResponse> {
    return request('/rules')
  },
  toggleRule(ruleId: string, enabled: boolean): Promise<{ rule: unknown }> {
    return request(`/rules/${encodeURIComponent(ruleId)}`, { method: 'PUT', body: jsonBody({ enabled }) })
  },
  reports(params: { risk?: string; q?: string } = {}): Promise<{ items: ReportItem[]; total: number }> {
    const sp = new URLSearchParams()
    if (params.risk && params.risk !== 'all') sp.set('risk', params.risk)
    if (params.q) sp.set('q', params.q)
    const qs = sp.toString()
    return request(`/reports${qs ? `?${qs}` : ''}`)
  },
  generateReport(contractId: string): Promise<{ report: ReportItem; message: string }> {
    return request(`/contracts/${encodeURIComponent(contractId)}/report`, { method: 'POST' })
  },
  confirmReport(reportId: string): Promise<{ report: ReportItem }> {
    return request(`/reports/${encodeURIComponent(reportId)}/confirm`, { method: 'POST' })
  },
  manualReviews(params: { status?: string; contractId?: string } = {}): Promise<ManualReviewListResponse> {
    const sp = new URLSearchParams()
    if (params.status && params.status !== 'all') sp.set('status', params.status)
    if (params.contractId) sp.set('contractId', params.contractId)
    const qs = sp.toString()
    return request(`/manual-reviews${qs ? `?${qs}` : ''}`)
  },
  claimManualReview(itemId: string): Promise<{ item: ManualReviewItem }> {
    return request(`/manual-reviews/${encodeURIComponent(itemId)}/claim`, { method: 'POST' })
  },
  updateManualReview(itemId: string, note: string): Promise<{ item: ManualReviewItem }> {
    return request(`/manual-reviews/${encodeURIComponent(itemId)}`, { method: 'PATCH', body: jsonBody({ note }) })
  },
  resolveManualReview(itemId: string, verdict: string, note?: string): Promise<{ item: ManualReviewItem; previousVerdict: string; resolvedVerdict: string }> {
    return request(`/manual-reviews/${encodeURIComponent(itemId)}/resolve`, {
      method: 'POST',
      body: jsonBody(note === undefined ? { verdict } : { verdict, note }),
    })
  },
  notifications(): Promise<{ items: NotificationItem[]; unread: number }> {
    return request('/notifications')
  },
  readNotifications(ids?: string[]): Promise<{ items: NotificationItem[]; unread: number }> {
    return request('/notifications/read', { method: 'POST', body: jsonBody(ids ? { ids } : {}) })
  },
  settings(): Promise<SettingsResponse> {
    return request('/settings')
  },
  updateSettings(patch: Partial<SettingsData>): Promise<{ settings: SettingsData; message: string }> {
    return request('/settings', { method: 'PUT', body: jsonBody(patch) })
  },
  search(q: string): Promise<SearchResults> {
    return request(`/search?q=${encodeURIComponent(q)}`)
  },
}

function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(header)
  if (utf8) {
    try {
      return decodeURIComponent(utf8[1])
    } catch {
      return utf8[1]
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header)
  return plain ? plain[1] : fallback
}

export async function downloadFromApi(path: string, fallbackName = 'download'): Promise<string> {
  const token = tokenStore.get()
  const headers: HeadersInit = token ? { Authorization: `Bearer ${token}` } : {}
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, { headers })
  } catch {
    throw new ApiError('下载失败：无法连接到审查服务。', 0)
  }
  if (!res.ok) {
    let payload: unknown = null
    try {
      payload = await res.json()
    } catch {
      payload = null
    }
    throw new ApiError(errorMessage(res.status, payload), res.status, payload)
  }
  const blob = await res.blob()
  const filename = filenameFromDisposition(res.headers.get('Content-Disposition'), fallbackName)
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 4000)
  return filename
}

export async function fetchBlobFromApi(path: string): Promise<{ blob: Blob; filename: string }> {
  const token = tokenStore.get()
  const headers: HeadersInit = token ? { Authorization: `Bearer ${token}` } : {}
  const res = await fetch(`${API_BASE}${path}`, { headers })
  if (!res.ok) {
    throw new ApiError('文件获取失败，请稍后重试。', res.status)
  }
  return {
    blob: await res.blob(),
    filename: filenameFromDisposition(res.headers.get('Content-Disposition'), 'report'),
  }
}

export function formatError(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return '操作失败，请稍后重试。'
}
