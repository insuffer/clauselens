export type RiskLevel = 'high' | 'medium' | 'low'
export type ContractStatus = 'completed' | 'reviewing' | 'pending'
export type TaskStatus = ContractStatus

export interface WorkspaceInfo {
  id: string
  name: string
  plan: string
  quotaUsed: number
  quotaTotal: number
}

export interface User {
  id: string
  name: string
  role: string
  permissionRole?: 'admin' | 'reviewer' | 'viewer' | string
  email: string
  phone: string
  avatarInitial: string
  company: string
  workspace: WorkspaceInfo
}

export interface AuthResponse {
  token: string
  user: User
}

export interface DashboardStat {
  key: string
  label: string
  value: string
  unit: string
  delta: string
  deltaTone: 'positive' | 'danger' | 'neutral'
  icon: 'file' | 'alert' | 'clock' | 'shield'
}

export interface TrendPoint {
  month: string
  contracts: number
  highRisk: number
}

export interface RiskDistribution {
  total: number
  high: number
  medium: number
  low: number
  note: string
}

export interface TaskItem {
  id: string
  contractId: string
  roundLabel?: string
  name: string
  code: string
  company: string
  type: string
  riskLevel: RiskLevel
  status: TaskStatus
  progress: number
  owner?: string
  updatedAt: string
  updatedLabel: string
  actionLabel: string
  actionKind: 'report' | 'progress' | 'start' | string
}

export interface DashboardData {
  greetingTitle: string
  greeting: string
  pendingTasks: number
  pendingReports: number
  stats: DashboardStat[]
  trend: TrendPoint[]
  riskDistribution: RiskDistribution
  recentTasks: TaskItem[]
  taskTotal: number
  quota: { used: number; total: number }
  user?: User
}

export interface ContractSummary {
  id: string
  code: string
  title: string
  type: string
  taskType: string
  riskLevel: RiskLevel
  riskScore: number
  status: ContractStatus
  counterparty: string
  amount: string
  period: string
  signDate: string
  updatedAt: string
  updatedLabel: string
  riskCount: number
  highRiskCount: number
  summary: string
  filename: string
  source: string
  isDynamic: boolean
}

export interface EvidenceRef {
  handle: string
  clauseId: string
  role: 'supports' | 'context'
  normalizedQuote: string
  rawQuote: string
  normalizedSpan: { start: number; end: number }
  doclingRefs?: string[]
  loc?: { page?: number | null; bbox?: number[] | null; blockId?: string | null }
  table?: unknown
}

export interface ExcludedCandidate {
  clauseId: string
  heading?: string
  reason: string
}

export interface NegativeEvidence {
  queries: string[]
  queryFamilies: string[]
  excluded: ExcludedCandidate[]
  fullScan: boolean
  scannedClauseIds?: string[]
  note: string
}

export interface CoverageSummary {
  status: 'sufficient' | 'partial' | 'unknown'
  queryFamilies: string[]
  fullScan: boolean
  candidateCount: number
}

export interface Suggestion {
  id: string
  riskId: string
  itemNo: string
  title: string
  content: string
  detail: string
  priority: number
  adopted: boolean
}

export interface RiskSuggestionBrief {
  id: string
  title: string
  content: string
  adopted: boolean
}

export interface RiskItem {
  id: string
  sortOrder: number
  clauseLabel: string
  clauseNo: string | null
  title: string
  category: string
  riskLevel: RiskLevel
  description: string
  clauseText: string
  ruleId: string
  ruleTitle: string
  verdict: string
  evidence: EvidenceRef[]
  negativeEvidence: NegativeEvidence | null
  coverage: CoverageSummary | null
  adopted: boolean
  suggestion: RiskSuggestionBrief | null
}

export interface RiskTypeCount {
  name: string
  count: number
  color: 'cyan' | 'blue' | 'purple' | 'green' | 'amber' | 'red' | string
}

export interface RiskSummary {
  total: number
  high: number
  medium: number
  low: number
  levelText: string
  suggestionText: string
  percentileText: string
  pendingHighText: string
  concentration: string
  density: string
  industryComparison: string
  types: RiskTypeCount[]
}

export interface ContractDetail {
  id: string
  code: string
  title: string
  type: string
  taskType: string
  riskLevel: RiskLevel
  riskScore: number
  status: ContractStatus
  summary: string
  parties: { partyA: string; partyB: string }
  meta: {
    code: string
    standardVersion: string
    filename: string
    owner: string
    wordCount: number
    clauseCount: number
    source: string
    createdAt: string
    updatedAt: string
    updatedLabel: string
    playbookId: string
    playbookSha256: string
    elapsedMs: number
    isDynamic: boolean
  }
  basicInfo: { label: string; value: string }[]
  riskSummary: RiskSummary
  risks: RiskItem[]
  suggestions: Suggestion[]
  suggestionTotal: number
  adoptedCount: number
  manualReviews?: ManualReviewItem[]
  tasks: TaskItem[]
  latestTask: TaskItem | null
  exportNote: string
}

export interface TemplateItem {
  id: string
  name: string
  category: string
  description: string
  clausesCount: number
  usageCount: number
  updatedAt: string
  tags: string[]
  content: string
}

export interface RuleCheck {
  type: 'numeric_bound' | 'assertion' | 'prohibition' | 'manual_only'
  field?: string
  unit?: string
  op?: string
  value?: number
  statement?: string
}

export interface RuleItem {
  id: string
  category: string
  title: string
  description: string
  check: RuleCheck
  checkType: RuleCheck['type']
  onMissing?: 'missing' | 'violated' | null
  risk: RiskLevel
  searchHints: {
    keywords: string[]
    synonyms: string[]
    clauseTypes: string[]
    queryFamilies: string[]
  }
  coveragePolicy?: { minQueryFamilies: number; requireFullScanForMissing: boolean } | null
  source: string
  suggestionHint?: string | null
  clauseType?: string
  enabled: boolean
  hitCount: number
}

export interface RulesResponse {
  items: RuleItem[]
  total: number
  playbookId: string
  playbookTitle: string
  sha256: string
  updatedAt?: string
}

export interface ReportItem {
  id: string
  contractId: string
  title: string
  contractCode: string
  type: string
  riskLevel: RiskLevel
  score: number
  createdAt: string
  createdLabel: string
  status: string
  confirmStatus: 'pending' | 'confirmed'
}

export type ManualReviewStatus = 'pending' | 'in_review' | 'resolved'
export type ManualReviewVerdict = 'ok' | 'violated' | 'missing'

export interface ManualReviewItem {
  id: string
  contractId: string
  contractTitle?: string | null
  contractCode?: string | null
  ruleId: string
  ruleTitle?: string | null
  reasonCode?: string | null
  status: ManualReviewStatus
  assignee?: string | null
  note?: string | null
  resolvedVerdict?: ManualReviewVerdict | null
  createdAt: string
  updatedAt: string
}

export interface ManualReviewListResponse {
  items: ManualReviewItem[]
  total: number
  counts: { pending: number; inReview: number; resolved: number }
}

export interface NotificationItem {
  id: string
  title: string
  body: string
  tone: 'high' | 'success' | 'info' | string
  createdLabel: string
  read: boolean
  link?: string | null
}

export interface SettingsData {
  workspaceName: string
  plan: string
  reviewStance: 'conservative' | 'balanced' | 'growth' | string
  defaultPlaybook: string
  autoGenerateReport: boolean
  lowRiskDigest: boolean
  highRiskReview: boolean
  notifyEmail: boolean
  notifySms: boolean
  notifyInApp: boolean
  dataRetentionDays: number
  strictEvidence: boolean
  language: string
}

export interface SettingsResponse {
  settings: SettingsData
  user: User
  defaults: SettingsData
}

export interface SearchResults {
  contracts: { id: string; title: string; code: string; riskLevel: RiskLevel }[]
  tasks: { id: string; contractId: string; name: string; code: string; status: TaskStatus }[]
  risks: { id: string; contractId: string; contractTitle: string; title: string; clauseLabel: string; riskLevel: RiskLevel; description: string }[]
  rules: { id: string; title: string; risk: RiskLevel; category: string }[]
  templates: { id: string; name: string; category: string; description: string }[]
}

export type ReviewMode = 'deterministic' | 'agent'

export interface ReviewUsage {
  model_requests?: number
  tool_attempts?: number
  tool_successes?: number
  input_tokens?: number
  output_tokens?: number
  [key: string]: unknown
}

export interface ReviewResponse {
  contract: ContractDetail
  elapsedMs?: number
  message?: string
  mode?: ReviewMode
  usage?: ReviewUsage
  exitCode?: number
}

export interface ContractListResponse {
  items: ContractSummary[]
  total: number
}

export interface TaskListResponse {
  items: TaskItem[]
  total: number
}

export interface TemplateListResponse {
  items: TemplateItem[]
  total: number
}

export interface ReportListResponse {
  items: ReportItem[]
  total: number
}
