import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronRight,
  ClipboardPaste,
  FileText,
  ListChecks,
  RefreshCw,
  Search,
  ShieldAlert,
  Upload,
} from 'lucide-react'
import { EmptyState, PageHeader, RiskPill, Spinner, StatusBadge } from '../components/ui'
import { api, formatError } from '../lib/api'
import { useReviewModal } from '../context/ReviewModalContext'
import type { ContractSummary, RiskLevel } from '../types'

type RiskFilter = 'all' | RiskLevel
type StatusFilter = 'all' | 'completed' | 'reviewing' | 'pending'

const RISK_FILTERS: { key: RiskFilter; label: string }[] = [
  { key: 'all', label: '全部风险' },
  { key: 'high', label: '高风险' },
  { key: 'medium', label: '中风险' },
  { key: 'low', label: '低风险' },
]

export default function ContractsPage() {
  const navigate = useNavigate()
  const { openReviewModal } = useReviewModal()
  const [searchParams, setSearchParams] = useSearchParams()
  const initialQuery = searchParams.get('q') || ''
  const [searchInput, setSearchInput] = useState(initialQuery)
  const [query, setQuery] = useState(initialQuery)
  const [risk, setRisk] = useState<RiskFilter>('all')
  const [status, setStatus] = useState<StatusFilter>('all')
  const [items, setItems] = useState<ContractSummary[]>([])
  const [allItems, setAllItems] = useState<ContractSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const urlQuery = searchParams.get('q') || ''
    if (urlQuery !== query) {
      setSearchInput(urlQuery)
      setQuery(urlQuery)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery(searchInput.trim())
      if (searchInput.trim()) setSearchParams({ q: searchInput.trim() }, { replace: true })
      else if (searchParams.get('q')) setSearchParams({}, { replace: true })
    }, 280)
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchInput])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [filtered, all] = await Promise.all([
        api.contracts({ q: query, risk, status }),
        api.contracts(),
      ])
      setItems(filtered.items)
      setAllItems(all.items)
    } catch (err) {
      setError(formatError(err))
    } finally {
      setLoading(false)
    }
  }, [query, risk, status])

  useEffect(() => {
    load()
  }, [load])

  const stats = useMemo(() => {
    const high = allItems.filter((c) => c.riskLevel === 'high').length
    const reviewing = allItems.filter((c) => c.status === 'reviewing' || c.status === 'pending').length
    const completed = allItems.filter((c) => c.status === 'completed').length
    return [
      { label: '合同总数', value: allItems.length, unit: '份', icon: FileText, tone: 'cyan' },
      { label: '高风险合同', value: high, unit: '份', icon: ShieldAlert, tone: 'red' },
      { label: '审查中 / 待审查', value: reviewing, unit: '份', icon: ListChecks, tone: 'amber' },
      { label: '已完成审查', value: completed, unit: '份', icon: CheckCircle2, tone: 'green' },
    ]
  }, [allItems])

  const resetFilters = () => {
    setSearchInput('')
    setQuery('')
    setRisk('all')
    setStatus('all')
    setSearchParams({}, { replace: true })
  }

  return (
    <div className="page contracts-page">
      <PageHeader
        title="合同审查"
        subtitle="集中管理企业合同，查看审查状态、风险等级与审查结论；支持上传合同或粘贴文本发起新的 AI 审查。"
        actions={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => openReviewModal('paste')}>
              <ClipboardPaste size={16} /> 粘贴文本
            </button>
            <button type="button" className="btn btn-primary" onClick={() => openReviewModal('file')}>
              <Upload size={16} /> 上传合同
            </button>
          </>
        }
      />

      <div className="summary-tile-grid four">
        {stats.map((item) => (
          <div className="card summary-tile" key={item.label}>
            <span className={`summary-tile-icon tone-${item.tone}`}><item.icon size={18} /></span>
            <div>
              <span>{item.label}</span>
              <strong>{item.value}<small>{item.unit}</small></strong>
            </div>
          </div>
        ))}
      </div>

      <section className="card filter-card">
        <div className="filter-search">
          <Search size={16} />
          <input
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder="搜索合同名称、编号、相对方或合同类型…"
            aria-label="搜索合同"
          />
          {loading && <Spinner size={15} />}
        </div>
        <div className="segmented-filter" role="group" aria-label="按风险等级筛选">
          {RISK_FILTERS.map((item) => (
            <button
              key={item.key}
              type="button"
              className={risk === item.key ? 'is-active' : ''}
              onClick={() => setRisk(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <select
          className="select-control"
          value={status}
          onChange={(event) => setStatus(event.target.value as StatusFilter)}
          aria-label="按审查状态筛选"
        >
          <option value="all">全部状态</option>
          <option value="completed">已完成</option>
          <option value="reviewing">审查中</option>
          <option value="pending">待审查</option>
        </select>
      </section>

      <section className="card table-card">
        <div className="table-card-head">
          <div>
            <h2>合同列表</h2>
            <span>共 {items.length} 份合同{query ? ` · 关键词「${query}」` : ''}</span>
          </div>
          {(query || risk !== 'all' || status !== 'all') && (
            <button type="button" className="link-button" onClick={resetFilters}>清除筛选</button>
          )}
        </div>

        {error ? (
          <div className="inline-error">
            <AlertTriangle size={18} />
            <span>{error}</span>
            <button type="button" className="btn btn-ghost btn-sm" onClick={load}><RefreshCw size={14} /> 重试</button>
          </div>
        ) : loading && items.length === 0 ? (
          <div className="table-loading"><Spinner size={18} /> 正在加载合同列表…</div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={<FileText size={24} />}
            title="没有找到符合条件的合同"
            description="可以调整搜索关键词或筛选条件，也可以上传一份新合同立即开始 AI 审查。"
            action={
              <button type="button" className="btn btn-primary" onClick={() => openReviewModal('file')}>
                <Upload size={15} /> 上传新合同
              </button>
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="data-table contracts-table">
              <thead>
                <tr>
                  <th>合同名称</th>
                  <th>合同类型</th>
                  <th>风险等级</th>
                  <th>审查状态</th>
                  <th>风险评分</th>
                  <th>风险条款</th>
                  <th>更新时间</th>
                  <th className="align-right">操作</th>
                </tr>
              </thead>
              <tbody>
                {items.map((contract) => (
                  <tr key={contract.id} className="clickable-row" onClick={() => navigate(`/tasks/${contract.id}`)}>
                    <td>
                      <div className="contract-cell">
                        <span className="contract-cell-icon"><FileText size={15} /></span>
                        <span className="contract-cell-text">
                          <strong>{contract.title}</strong>
                          <small>{contract.code} · {contract.counterparty}</small>
                        </span>
                      </div>
                    </td>
                    <td className="muted-cell">{contract.type}</td>
                    <td><RiskPill level={contract.riskLevel} /></td>
                    <td><StatusBadge status={contract.status} /></td>
                    <td>
                      <span className={`score-chip level-${contract.riskLevel}`}>{contract.riskScore}</span>
                    </td>
                    <td className="muted-cell">{contract.riskCount} 条{contract.highRiskCount > 0 && <em className="high-count"> · 高风险 {contract.highRiskCount}</em>}</td>
                    <td className="muted-cell">{contract.updatedLabel}</td>
                    <td className="align-right">
                      <button
                        type="button"
                        className="table-action"
                        onClick={(event) => {
                          event.stopPropagation()
                          navigate(`/tasks/${contract.id}`)
                        }}
                      >
                        {contract.status === 'completed' ? '查看报告' : contract.status === 'reviewing' ? '查看进度' : '查看详情'}
                        <ChevronRight size={14} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="page-foot-link">
        <button type="button" className="link-with-arrow" onClick={() => navigate('/tasks')}>
          查看全部审查任务 <ArrowRight size={14} />
        </button>
      </div>
    </div>
  )
}
