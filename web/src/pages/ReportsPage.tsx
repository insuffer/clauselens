import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Clock3,
  Download,
  FileText,
  RefreshCw,
  Search,
  ShieldAlert,
} from 'lucide-react'
import { EmptyState, PageHeader, RiskPill, Spinner } from '../components/ui'
import { api, downloadFromApi, formatError } from '../lib/api'
import { useToast } from '../context/ToastContext'
import type { ReportItem, RiskLevel } from '../types'

type RiskFilter = 'all' | RiskLevel
type DownloadKind = 'pdf' | 'word' | 'html'

export default function ReportsPage() {
  const navigate = useNavigate()
  const { pushToast } = useToast()
  const [items, setItems] = useState<ReportItem[]>([])
  const [allItems, setAllItems] = useState<ReportItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [risk, setRisk] = useState<RiskFilter>('all')
  const [searchInput, setSearchInput] = useState('')
  const [query, setQuery] = useState('')
  const [downloading, setDownloading] = useState<string | null>(null)
  const [confirming, setConfirming] = useState<string | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(searchInput.trim()), 260)
    return () => window.clearTimeout(timer)
  }, [searchInput])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [filtered, all] = await Promise.all([api.reports({ risk, q: query }), api.reports()])
      setItems(filtered.items)
      setAllItems(all.items)
    } catch (err) {
      setError(formatError(err))
    } finally {
      setLoading(false)
    }
  }, [risk, query])

  useEffect(() => {
    load()
  }, [load])

  const stats = useMemo(() => {
    const pending = allItems.filter((r) => r.confirmStatus === 'pending').length
    const high = allItems.filter((r) => r.riskLevel === 'high').length
    const confirmed = allItems.filter((r) => r.confirmStatus === 'confirmed').length
    return [
      { label: '审查报告', value: allItems.length, unit: '份', icon: FileText, tone: 'cyan' },
      { label: '待确认报告', value: pending, unit: '份', icon: Clock3, tone: 'amber' },
      { label: '高风险报告', value: high, unit: '份', icon: ShieldAlert, tone: 'red' },
      { label: '已确认归档', value: confirmed, unit: '份', icon: CheckCircle2, tone: 'green' },
    ]
  }, [allItems])

  const handleDownload = async (report: ReportItem, format: DownloadKind) => {
    const key = `${report.id}-${format}`
    if (downloading) return
    setDownloading(key)
    try {
      const ext = format === 'word' ? 'docx' : format
      const fallback = `${report.title}.${ext}`
      const name = await downloadFromApi(`/reports/${report.id}/download?format=${format}`, fallback)
      pushToast(`报告已开始下载：${name}`, 'success')
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setDownloading(null)
    }
  }

  const handleConfirm = async (report: ReportItem) => {
    if (confirming) return
    setConfirming(report.id)
    try {
      await api.confirmReport(report.id)
      pushToast(`已确认报告「${report.title}」，高风险条款已进入人工复核留痕。`, 'success')
      await load()
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setConfirming(null)
    }
  }

  return (
    <div className="page reports-page">
      <PageHeader
        title="报告中心"
        subtitle="集中管理所有审查报告，支持 PDF / Word / HTML 导出；报告由代码确定性渲染，可点击回链原文证据并保留修改留痕。"
        actions={
          <button type="button" className="btn btn-ghost" onClick={() => navigate('/tasks')}>
            <FileText size={15} /> 查看审查任务
          </button>
        }
      />

      <div className="summary-tile-grid four">
        {stats.map((item) => (
          <div className="card summary-tile" key={item.label}>
            <span className={`summary-tile-icon tone-${item.tone}`}><item.icon size={18} /></span>
            <div><span>{item.label}</span><strong>{item.value}<small>{item.unit}</small></strong></div>
          </div>
        ))}
      </div>

      <section className="card filter-card">
        <div className="filter-search">
          <Search size={16} />
          <input
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder="搜索报告名称或合同编号…"
            aria-label="搜索报告"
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
        <div className="table-card-head">
          <div>
            <h2>审查报告列表</h2>
            <span>共 {items.length} 份报告 · 待确认报告需由法务人员确认后归档</span>
          </div>
        </div>

        {error ? (
          <div className="inline-error">
            <AlertTriangle size={18} />
            <span>{error}</span>
            <button type="button" className="btn btn-ghost btn-sm" onClick={load}><RefreshCw size={14} /> 重试</button>
          </div>
        ) : loading && items.length === 0 ? (
          <div className="table-loading"><Spinner size={18} /> 正在加载审查报告…</div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={<BarChart3 size={24} />}
            title="暂未找到审查报告"
            description="调整筛选条件，或进入审查任务生成一份新报告。"
            action={<button type="button" className="btn btn-primary" onClick={() => navigate('/tasks')}>查看审查任务</button>}
          />
        ) : (
          <div className="table-wrap">
            <table className="data-table reports-table">
              <thead>
                <tr>
                  <th>报告名称</th>
                  <th>合同类型</th>
                  <th>风险等级</th>
                  <th>综合评分</th>
                  <th>生成时间</th>
                  <th>状态</th>
                  <th className="align-right">导出 / 操作</th>
                </tr>
              </thead>
              <tbody>
                {items.map((report) => (
                  <tr key={report.id}>
                    <td>
                      <button
                        type="button"
                        className="contract-cell contract-cell-button"
                        onClick={() => navigate(`/tasks/${report.contractId}`)}
                        title="查看合同审查详情"
                      >
                        <span className="contract-cell-icon"><FileText size={15} /></span>
                        <span className="contract-cell-text">
                          <strong>{report.title}</strong>
                          <small>{report.contractCode} · {report.id.toUpperCase()}</small>
                        </span>
                      </button>
                    </td>
                    <td className="muted-cell">{report.type}</td>
                    <td><RiskPill level={report.riskLevel} /></td>
                    <td><span className={`score-chip level-${report.riskLevel}`}>{report.score}</span></td>
                    <td className="muted-cell">{report.createdLabel}</td>
                    <td>
                      <span className={`confirm-badge ${report.confirmStatus === 'confirmed' ? 'is-confirmed' : 'is-pending'}`}>
                        <i />
                        {report.confirmStatus === 'confirmed' ? '已确认' : '待确认'}
                      </span>
                    </td>
                    <td>
                      <div className="report-actions">
                        {report.confirmStatus === 'pending' && (
                          <button
                            type="button"
                            className="btn btn-ghost btn-xs confirm-btn"
                            onClick={() => handleConfirm(report)}
                            disabled={confirming === report.id}
                          >
                            {confirming === report.id ? <Spinner size={12} /> : <CheckCircle2 size={13} />} 确认
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={() => handleDownload(report, 'pdf')}
                          disabled={downloading !== null}
                          title="导出 PDF"
                        >
                          {downloading === `${report.id}-pdf` ? <Spinner size={12} /> : <Download size={13} />} PDF
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={() => handleDownload(report, 'word')}
                          disabled={downloading !== null}
                          title="导出 Word"
                        >
                          {downloading === `${report.id}-word` ? <Spinner size={12} /> : <FileText size={13} />} Word
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={() => handleDownload(report, 'html')}
                          disabled={downloading !== null}
                          title="下载离线 HTML 报告"
                        >
                          {downloading === `${report.id}-html` ? <Spinner size={12} /> : <Download size={13} />} HTML
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="reports-footnote">
        <ShieldAlert size={15} />
        <span>提示：报告中的风险结论仅用于辅助人工审阅，不构成正式法律意见；确认报告代表法务人员已阅读并接受后续复核责任。</span>
      </div>
    </div>
  )
}
