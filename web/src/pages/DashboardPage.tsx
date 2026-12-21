import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  ChevronRight,
  Clock3,
  CloudUpload,
  ClipboardPaste,
  FileText,
  ListChecks,
  RefreshCw,
  ShieldCheck,
  Upload,
} from 'lucide-react'
import { DonutChart, TrendChart } from '../components/Charts'
import { PageHeader, RiskPill, Spinner, StatusBadge } from '../components/ui'
import { api, formatError } from '../lib/api'
import { useReviewModal } from '../context/ReviewModalContext'
import type { DashboardData, DashboardStat } from '../types'

const STAT_ICONS = {
  file: FileText,
  alert: AlertTriangle,
  clock: Clock3,
  shield: ShieldCheck,
} as const

function StatIcon({ icon }: { icon: DashboardStat['icon'] }) {
  const Icon = STAT_ICONS[icon] || FileText
  return (
    <span className={`stat-icon stat-icon-${icon}`}>
      <Icon size={15} strokeWidth={2} />
    </span>
  )
}

function DashboardSkeleton() {
  return (
    <div className="page dashboard-page">
      <div className="skeleton-head">
        <div className="skeleton-line w-30 tall" />
        <div className="skeleton-line w-50" />
      </div>
      <div className="skeleton-block banner-skeleton" />
      <div className="stat-grid">
        {[0, 1, 2, 3].map((i) => <div className="skeleton-block stat-skeleton" key={i} />)}
      </div>
      <div className="dash-grid">
        <div className="skeleton-block chart-skeleton" />
        <div className="skeleton-block chart-skeleton" />
      </div>
      <div className="skeleton-block table-skeleton" />
    </div>
  )
}

export default function DashboardPage() {
  const navigate = useNavigate()
  const { openReviewModal } = useReviewModal()
  const [data, setData] = useState<DashboardData | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const res = await api.dashboard()
      setData(res)
    } catch (err) {
      setError(formatError(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  if (loading && !data) return <DashboardSkeleton />

  if (error && !data) {
    return (
      <div className="page">
        <div className="error-panel">
          <AlertTriangle size={26} />
          <h2>工作台数据加载失败</h2>
          <p>{error}</p>
          <button type="button" className="btn btn-primary" onClick={load}>
            <RefreshCw size={15} /> 重新加载
          </button>
        </div>
      </div>
    )
  }

  if (!data) return null

  const dist = data.riskDistribution
  const total = Math.max(1, dist.total)
  const pct = (value: number) => `${((value / total) * 100).toFixed(1)}%`
  const quotaPct = data.user?.workspace
    ? Math.min(100, Math.round((data.user.workspace.quotaUsed / Math.max(1, data.user.workspace.quotaTotal)) * 100))
    : Math.min(100, Math.round((data.quota.used / Math.max(1, data.quota.total)) * 100))

  return (
    <div className="page dashboard-page">
      <PageHeader
        title={data.greetingTitle}
        subtitle={data.greeting}
        actions={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => navigate('/tasks?filter=pending')}>
              <ListChecks size={16} /> 批量审查
            </button>
            <button type="button" className="btn btn-primary" onClick={() => openReviewModal('file')}>
              <Upload size={16} /> 上传合同
            </button>
          </>
        }
      />

      <section className="upload-banner">
        <div className="upload-banner-left">
          <span className="upload-banner-icon">
            <CloudUpload size={24} strokeWidth={1.9} />
          </span>
          <div>
            <h2>上传合同，开始 AI 审查</h2>
            <p>支持 PDF / DOCX，单份不超过 50MB；上传后自动完成风险识别、修改建议与报告生成。</p>
          </div>
        </div>
        <div className="upload-banner-actions">
          <button type="button" className="btn btn-primary" onClick={() => openReviewModal('file')}>
            <Upload size={16} /> 选择合同文件
          </button>
          <button type="button" className="btn btn-ghost" onClick={() => openReviewModal('paste')}>
            <ClipboardPaste size={16} /> 粘贴文本
          </button>
        </div>
      </section>

      <div className="stat-grid">
        {data.stats.map((stat) => (
          <article className="card stat-card" key={stat.key}>
            <div className="stat-card-top">
              <span className="stat-label">{stat.label}</span>
              <StatIcon icon={stat.icon} />
            </div>
            <div className="stat-card-bottom">
              <span className="stat-value">
                {stat.value}
                <small>{stat.unit}</small>
              </span>
              <span className={`stat-delta delta-${stat.deltaTone}`}>{stat.delta}</span>
            </div>
          </article>
        ))}
      </div>

      <div className="dash-grid">
        <section className="card trend-card">
          <div className="card-head">
            <h2>近 6 个月审查趋势</h2>
            <div className="chart-legend">
              <span><i className="legend-dot cyan" /> 审查合同数</span>
              <span><i className="legend-dot red" /> 高风险条款</span>
            </div>
          </div>
          <div className="trend-chart-wrap">
            <TrendChart data={data.trend} />
          </div>
        </section>

        <section className="card risk-dist-card">
          <div className="card-head">
            <h2>风险等级分布</h2>
            <span className="card-head-note">共 {dist.total} 条</span>
          </div>
          <div className="risk-dist-body">
            <DonutChart
              size={160}
              thickness={18}
              centerValue={dist.total}
              centerLabel="风险条款"
              segments={[
                { value: dist.high, color: '#ff6b7a' },
                { value: dist.medium, color: '#f5b24a' },
                { value: dist.low, color: '#42d9a5' },
              ]}
            />
            <div className="risk-dist-legend">
              <div className="risk-legend-row">
                <span><i className="legend-dot red" /> 高风险</span>
                <strong>{dist.high}</strong>
                <small>{pct(dist.high)}</small>
              </div>
              <div className="risk-legend-row">
                <span><i className="legend-dot amber" /> 中风险</span>
                <strong>{dist.medium}</strong>
                <small>{pct(dist.medium)}</small>
              </div>
              <div className="risk-legend-row">
                <span><i className="legend-dot green" /> 低风险</span>
                <strong>{dist.low}</strong>
                <small>{pct(dist.low)}</small>
              </div>
            </div>
          </div>
          <div className="risk-dist-note">
            <ShieldCheck size={14} />
            <span>{dist.note}</span>
          </div>
        </section>
      </div>

      <section className="card recent-card">
        <div className="recent-head">
          <div className="recent-title">
            <h2>近期审查任务</h2>
            <span>共 {data.taskTotal} 个任务</span>
          </div>
          <button type="button" className="link-with-arrow" onClick={() => navigate('/tasks')}>
            查看全部 <ArrowRight size={15} />
          </button>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>合同名称</th>
                <th>合同类型</th>
                <th>风险等级</th>
                <th>审查状态</th>
                <th>更新时间</th>
                <th className="align-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {data.recentTasks.map((task) => (
                <tr
                  key={task.id}
                  className="clickable-row"
                  onClick={() => navigate(`/tasks/${task.contractId}`)}
                >
                  <td>
                    <div className="contract-cell">
                      <span className="contract-cell-icon"><FileText size={15} /></span>
                      <span className="contract-cell-text">
                        <strong>{task.name}</strong>
                        <small>{task.code} · {task.company}</small>
                      </span>
                    </div>
                  </td>
                  <td className="muted-cell">{task.type}</td>
                  <td><RiskPill level={task.riskLevel} /></td>
                  <td><StatusBadge status={task.status} /></td>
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
      </section>

      {loading && (
        <div className="refreshing-indicator">
          <Spinner size={14} /> 正在刷新…
        </div>
      )}
      <span className="sr-only" aria-live="polite">审查额度已使用 {quotaPct}%</span>
    </div>
  )
}
