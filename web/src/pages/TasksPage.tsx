import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  ClipboardPaste,
  Clock3,
  FileText,
  ListChecks,
  RefreshCw,
  Search,
  Upload,
} from 'lucide-react'
import { EmptyState, PageHeader, RiskPill, Spinner, StatusBadge } from '../components/ui'
import { api, formatError } from '../lib/api'
import { useReviewModal } from '../context/ReviewModalContext'
import type { RiskLevel, TaskItem } from '../types'

type StatusFilter = 'all' | 'pending' | 'reviewing' | 'completed'
type RiskFilter = 'all' | RiskLevel

const STATUS_TABS: { key: StatusFilter; label: string }[] = [
  { key: 'all', label: '全部任务' },
  { key: 'pending', label: '待处理' },
  { key: 'reviewing', label: '审查中' },
  { key: 'completed', label: '已完成' },
]

export default function TasksPage() {
  const navigate = useNavigate()
  const { openReviewModal } = useReviewModal()
  const [searchParams, setSearchParams] = useSearchParams()
  const initialStatus = (searchParams.get('filter') === 'pending' ? 'pending' : 'all') as StatusFilter
  const [status, setStatus] = useState<StatusFilter>(initialStatus)
  const [risk, setRisk] = useState<RiskFilter>('all')
  const [searchInput, setSearchInput] = useState('')
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<TaskItem[]>([])
  const [allItems, setAllItems] = useState<TaskItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(searchInput.trim()), 260)
    return () => window.clearTimeout(timer)
  }, [searchInput])

  useEffect(() => {
    if (status === 'all') {
      if (searchParams.get('filter')) setSearchParams({}, { replace: true })
    } else if (status === 'pending') {
      setSearchParams({ filter: 'pending' }, { replace: true })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [filtered, all] = await Promise.all([
        api.tasks({ q: query, status, risk }),
        api.tasks(),
      ])
      setItems(filtered.items)
      setAllItems(all.items)
    } catch (err) {
      setError(formatError(err))
    } finally {
      setLoading(false)
    }
  }, [query, status, risk])

  useEffect(() => {
    load()
  }, [load])

  const counts = useMemo(() => {
    return {
      all: allItems.length,
      pending: allItems.filter((t) => t.status === 'pending' || t.status === 'reviewing').length,
      reviewing: allItems.filter((t) => t.status === 'reviewing').length,
      completed: allItems.filter((t) => t.status === 'completed').length,
    }
  }, [allItems])

  const tabCount = (key: StatusFilter) => (key === 'all' ? counts.all : key === 'completed' ? counts.completed : key === 'reviewing' ? counts.reviewing : counts.pending)

  const highCount = allItems.filter((t) => t.riskLevel === 'high').length

  const resetFilters = () => {
    setSearchInput('')
    setQuery('')
    setStatus('all')
    setRisk('all')
  }

  return (
    <div className="page tasks-page">
      <PageHeader
        title="审查任务"
        subtitle="追踪每一轮 AI 审查任务的状态与进度；每条规则独立执行并产出一个终态结论，覆盖数量始终与规则数一致。"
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
        <div className="card summary-tile">
          <span className="summary-tile-icon tone-cyan"><ListChecks size={18} /></span>
          <div><span>任务总数</span><strong>{counts.all}<small>个</small></strong></div>
        </div>
        <div className="card summary-tile">
          <span className="summary-tile-icon tone-amber"><Clock3 size={18} /></span>
          <div><span>待处理任务</span><strong>{counts.pending}<small>个</small></strong></div>
        </div>
        <div className="card summary-tile">
          <span className="summary-tile-icon tone-green"><CheckCircle2 size={18} /></span>
          <div><span>已完成任务</span><strong>{counts.completed}<small>个</small></strong></div>
        </div>
        <div className="card summary-tile">
          <span className="summary-tile-icon tone-red"><AlertTriangle size={18} /></span>
          <div><span>高风险任务</span><strong>{highCount}<small>个</small></strong></div>
        </div>
      </div>

      <section className="card filter-card tasks-filter-card">
        <div className="filter-search">
          <Search size={16} />
          <input
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder="搜索任务名称、合同编号或合同相对方…"
            aria-label="搜索审查任务"
          />
          {loading && <Spinner size={15} />}
        </div>
        <div className="segmented-filter" role="group" aria-label="按风险等级筛选">
          {(['all', 'high', 'medium', 'low'] as RiskFilter[]).map((key) => (
            <button key={key} type="button" className={risk === key ? 'is-active' : ''} onClick={() => setRisk(key)}>
              {key === 'all' ? '全部风险' : key === 'high' ? '高风险' : key === 'medium' ? '中风险' : '低风险'}
            </button>
          ))}
        </div>
      </section>

      <section className="card table-card">
        <div className="task-tabs-head">
          <div className="task-tabs" role="tablist" aria-label="按任务状态筛选">
            {STATUS_TABS.map((tab) => (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={status === tab.key}
                className={`risk-tab ${status === tab.key ? 'is-active' : ''}`}
                onClick={() => setStatus(tab.key)}
              >
                {tab.label} {tabCount(tab.key)}
              </button>
            ))}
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
          <div className="table-loading"><Spinner size={18} /> 正在加载审查任务…</div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={<ListChecks size={24} />}
            title="当前筛选条件下没有审查任务"
            description="调整筛选条件，或上传一份新合同发起 AI 审查。"
            action={<button type="button" className="btn btn-primary" onClick={() => openReviewModal('file')}><Upload size={15} /> 上传合同</button>}
          />
        ) : (
          <div className="table-wrap">
            <table className="data-table tasks-table">
              <thead>
                <tr>
                  <th>任务 / 合同名称</th>
                  <th>合同相对方</th>
                  <th>合同类型</th>
                  <th>风险等级</th>
                  <th>审查状态</th>
                  <th>负责人</th>
                  <th>更新时间</th>
                  <th className="align-right">操作</th>
                </tr>
              </thead>
              <tbody>
                {items.map((task) => (
                  <tr key={task.id} className="clickable-row" onClick={() => navigate(`/tasks/${task.contractId}`)}>
                    <td>
                      <div className="contract-cell">
                        <span className="contract-cell-icon"><FileText size={15} /></span>
                        <span className="contract-cell-text">
                          <strong>{task.name}</strong>
                          <small>{task.code} · {task.roundLabel || 'AI 审查'}</small>
                        </span>
                      </div>
                    </td>
                    <td className="muted-cell">{task.company}</td>
                    <td className="muted-cell">{task.type}</td>
                    <td><RiskPill level={task.riskLevel} /></td>
                    <td>
                      <div className="status-with-progress">
                        <StatusBadge status={task.status} />
                        {task.status === 'reviewing' && (
                          <span className="mini-progress" title={`审查进度 ${task.progress}%`}>
                            <i style={{ width: `${task.progress}%` }} />
                            <small>{task.progress}%</small>
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="muted-cell">{task.owner || '林知远'}</td>
                    <td className="muted-cell">{task.updatedLabel}</td>
                    <td className="align-right">
                      <button
                        type="button"
                        className="table-action"
                        onClick={(event) => {
                          event.stopPropagation()
                          navigate(`/tasks/${task.contractId}`)
                        }}
                      >
                        {task.actionLabel} <ChevronRight size={14} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
