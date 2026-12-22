import { useCallback, useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronRight,
  Clock3,
  Download,
  FileCheck2,
  FileDown,
  FileText,
  Filter,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import Modal from '../components/Modal'
import { DonutChart, ScoreRing } from '../components/Charts'
import { EmptyState, RiskPill, StatusBadge, Spinner } from '../components/ui'
import { api, downloadFromApi, fetchBlobFromApi, formatError } from '../lib/api'
import { useToast } from '../context/ToastContext'
import type { ContractDetail, ReportItem, RiskItem, RiskLevel, Suggestion } from '../types'

type RiskFilter = 'all' | RiskLevel
type DownloadFormat = 'pdf' | 'word' | 'html'

const RISK_ORDER: Record<RiskLevel, number> = { high: 0, medium: 1, low: 2 }

function DetailSkeleton() {
  return (
    <div className="detail-page">
      <div className="detail-head">
        <div className="skeleton-block" style={{ width: 34, height: 34, borderRadius: 10 }} />
        <div className="detail-title-block">
          <div className="skeleton-line w-40 tall" />
          <div className="skeleton-line w-60" />
        </div>
      </div>
      <div className="detail-grid">
        <div className="detail-main">
          <div className="skeleton-block" style={{ height: 176, borderRadius: 14 }} />
          <div className="skeleton-block" style={{ height: 390, borderRadius: 14 }} />
          <div className="skeleton-block" style={{ height: 200, borderRadius: 14 }} />
        </div>
        <div className="detail-side">
          <div className="skeleton-block" style={{ height: 132, borderRadius: 14 }} />
          <div className="skeleton-block" style={{ height: 292, borderRadius: 14 }} />
          <div className="skeleton-block" style={{ height: 158, borderRadius: 14 }} />
          <div className="skeleton-block" style={{ height: 190, borderRadius: 14 }} />
        </div>
      </div>
    </div>
  )
}

function riskColorClass(color: string): string {
  const known = ['cyan', 'blue', 'purple', 'green', 'amber', 'red']
  return known.includes(color) ? color : 'cyan'
}

export default function ContractDetailPage() {
  const { contractId } = useParams<{ contractId: string }>()
  const navigate = useNavigate()
  const location = useLocation()
  const { pushToast } = useToast()

  const [detail, setDetail] = useState<ContractDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState<RiskFilter>('all')
  const [expanded, setExpanded] = useState(false)
  const [riskModalId, setRiskModalId] = useState<string | null>(null)
  const [suggestionsOpen, setSuggestionsOpen] = useState(false)
  const [adoptingId, setAdoptingId] = useState<string | null>(null)
  const [generating, setGenerating] = useState(false)
  const [report, setReport] = useState<ReportItem | null>(null)
  const [reportModalOpen, setReportModalOpen] = useState(false)
  const [downloading, setDownloading] = useState<DownloadFormat | 'contract' | null>(null)

  const load = useCallback(async () => {
    if (!contractId) return
    setLoading(true)
    setError('')
    try {
      const res = await api.contract(contractId)
      setDetail(res)
      setReport(null)
    } catch (err) {
      setError(formatError(err))
      setDetail(null)
    } finally {
      setLoading(false)
    }
  }, [contractId])

  useEffect(() => {
    setFilter('all')
    setExpanded(false)
    setRiskModalId(null)
    setSuggestionsOpen(false)
    setReportModalOpen(false)
    load()
  }, [load])

  const activeRisk = useMemo(
    () => (detail && riskModalId ? detail.risks.find((r) => r.id === riskModalId) || null : null),
    [detail, riskModalId],
  )

  const counts = detail
    ? {
        all: detail.risks.length,
        high: detail.risks.filter((r) => r.riskLevel === 'high').length,
        medium: detail.risks.filter((r) => r.riskLevel === 'medium').length,
        low: detail.risks.filter((r) => r.riskLevel === 'low').length,
      }
    : { all: 0, high: 0, medium: 0, low: 0 }

  const filteredRisks = useMemo(() => {
    if (!detail) return []
    const list = filter === 'all' ? detail.risks : detail.risks.filter((r) => r.riskLevel === filter)
    return [...list].sort((a, b) => a.sortOrder - b.sortOrder)
  }, [detail, filter])

  const visibleRisks = expanded ? filteredRisks : filteredRisks.slice(0, 5)
  const topSuggestions = detail ? [...detail.suggestions].sort((a, b) => a.priority - b.priority).slice(0, 2) : []

  const goBack = () => {
    if (location.key && location.key !== 'default') navigate(-1)
    else navigate('/tasks')
  }

  const adoptSuggestion = async (suggestionId: string, next: boolean) => {
    if (!detail || adoptingId) return
    setAdoptingId(suggestionId)
    try {
      const res = await api.adoptSuggestion(detail.id, suggestionId, next)
      setDetail(res.contract)
      pushToast(next ? '已采纳建议，修改内容已同步至审查报告。' : '已取消采纳该建议。', 'success')
      setReport(null)
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setAdoptingId(null)
    }
  }

  const ensureReport = async (): Promise<ReportItem> => {
    if (!detail) throw new Error('合同尚未加载')
    if (report) return report
    const res = await api.generateReport(detail.id)
    setReport(res.report)
    return res.report
  }

  const handleGenerateReport = async () => {
    if (!detail || generating) return
    setGenerating(true)
    try {
      const res = await api.generateReport(detail.id)
      setReport(res.report)
      setReportModalOpen(true)
      pushToast('审查报告已生成，可导出 PDF / Word / HTML。', 'success')
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setGenerating(false)
    }
  }

  const handleDownloadReport = async (format: DownloadFormat) => {
    if (!detail || downloading) return
    setDownloading(format)
    try {
      const rep = await ensureReport()
      const ext = format === 'word' ? 'docx' : format
      const name = await downloadFromApi(
        `/reports/${rep.id}/download?format=${format}`,
        `${detail.title}_审查报告.${ext}`,
      )
      pushToast(`报告已开始下载：${name}`, 'success')
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setDownloading(null)
    }
  }

  const handlePreviewReport = async (format: DownloadFormat) => {
    if (!detail) return
    try {
      const rep = await ensureReport()
      const { blob } = await fetchBlobFromApi(`/reports/${rep.id}/download?format=${format}`)
      const url = URL.createObjectURL(blob)
      window.open(url, '_blank', 'noopener,noreferrer')
      window.setTimeout(() => URL.revokeObjectURL(url), 60000)
    } catch (err) {
      pushToast(formatError(err), 'error')
    }
  }

  const handleDownloadContract = async () => {
    if (!detail || downloading) return
    setDownloading('contract')
    try {
      const name = await downloadFromApi(
        `/contracts/${detail.id}/download?format=original`,
        detail.meta.filename || `${detail.title}.docx`,
      )
      pushToast(`合同原文已开始下载：${name}`, 'success')
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setDownloading(null)
    }
  }

  if (loading && !detail) return <DetailSkeleton />

  if (error || !detail) {
    return (
      <div className="page">
        <div className="error-panel">
          <AlertTriangle size={26} />
          <h2>无法加载审查任务</h2>
          <p>{error || '未找到该合同或审查任务，可能已被移除。'}</p>
          <div className="error-panel-actions">
            <button type="button" className="btn btn-ghost" onClick={goBack}><ArrowLeft size={15} /> 返回</button>
            <button type="button" className="btn btn-primary" onClick={load}><RefreshCw size={15} /> 重新加载</button>
          </div>
        </div>
      </div>
    )
  }

  const summary = detail.riskSummary
  const total = Math.max(1, summary.total)
  const percent = (count: number) => `${Math.round((count / total) * 100)}%`
  const task = detail.latestTask
  const progress = task?.progress ?? (detail.status === 'completed' ? 100 : detail.status === 'reviewing' ? 64 : 0)
  const tabs: { key: RiskFilter; label: string; count: number }[] = [
    { key: 'all', label: '全部', count: counts.all },
    { key: 'high', label: '高风险', count: counts.high },
    { key: 'medium', label: '中风险', count: counts.medium },
    { key: 'low', label: '低风险', count: counts.low },
  ]
  const topType = summary.types[0]

  return (
    <div className="page detail-page">
      <header className="detail-head">
        <button type="button" className="back-button" onClick={goBack} aria-label="返回">
          <ArrowLeft size={18} />
        </button>
        <div className="detail-title-block">
          <div className="detail-title-row">
            <h1>{detail.title}</h1>
            <RiskPill level={detail.riskLevel} />
            <StatusBadge status={detail.status} />
          </div>
          <p>
            合同编号 {detail.code}
            <span>·</span> 甲方 {detail.parties.partyA}
            <span>·</span> 乙方 {detail.parties.partyB}
          </p>
        </div>
        <div className="detail-actions">
          <button type="button" className="btn btn-ghost" onClick={handleDownloadContract} disabled={downloading !== null}>
            {downloading === 'contract' ? <Spinner size={15} /> : <Download size={15} />} 下载合同
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleGenerateReport}
            disabled={generating}
          >
            {generating ? <Spinner size={15} /> : <FileText size={16} />} 生成审查报告
          </button>
        </div>
      </header>

      {detail.status !== 'completed' && (
        <div className="review-banner">
          <span className="review-banner-icon">
            {detail.status === 'reviewing' ? <Spinner size={16} /> : <Clock3 size={16} />}
          </span>
          <div className="review-banner-main">
            <strong>
              {detail.status === 'reviewing' ? 'AI 正在逐条审查合同' : '审查任务已创建，等待开始'}
              {detail.status === 'reviewing' && ` · 当前进度 ${progress}%`}
            </strong>
            <div className="review-progress"><span style={{ width: `${progress}%` }} /></div>
          </div>
          <span className="review-banner-note">
            {detail.status === 'pending'
              ? '可先查看已提取的合同信息；如为预审记录，请以最终审查结果为准。'
              : '正在执行条款检索、证据签发与覆盖校验，完成后自动更新报告。'}
          </span>
        </div>
      )}

      <div className="detail-grid">
        <div className="detail-main">
          {/* Basic information */}
          <section className="card info-card">
            <div className="info-head">
              <h2>合同基本信息</h2>
              <span className="standard-badge">
                <ShieldCheck size={14} /> 已匹配标准条款库 {detail.meta.standardVersion}
              </span>
            </div>
            <div className="info-grid">
              {detail.basicInfo.map((item) => (
                <div className="info-item" key={item.label}>
                  <span>{item.label}</span>
                  <strong>{item.value}</strong>
                </div>
              ))}
            </div>
          </section>

          {/* Risk list */}
          <section className="card risk-list-card">
            <div className="risk-card-head">
              <div className="risk-card-title">
                <h2>风险条款列表</h2>
                <span>共 {summary.total} 条</span>
              </div>
              <span className="sort-chip">
                <Filter size={13} /> 按风险优先
              </span>
            </div>

            <div className="risk-tabs" role="tablist" aria-label="按风险等级筛选">
              {tabs.map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  role="tab"
                  aria-selected={filter === tab.key}
                  className={`risk-tab ${filter === tab.key ? 'is-active' : ''}`}
                  onClick={() => {
                    setFilter(tab.key)
                    setExpanded(false)
                  }}
                >
                  {tab.label} {tab.count}
                </button>
              ))}
            </div>

            {visibleRisks.length === 0 ? (
              <EmptyState
                icon={<CheckCircle2 size={24} />}
                title={filter === 'high' ? '未发现高风险条款' : filter === 'medium' ? '未发现中风险条款' : filter === 'low' ? '未发现低风险条款' : '未发现风险条款'}
                description="当前筛选条件下没有需要提示的风险，可切换其他风险等级查看。"
              />
            ) : (
              <div className="risk-rows">
                {visibleRisks.map((risk) => (
                  <button
                    type="button"
                    key={risk.id}
                    className="risk-row"
                    onClick={() => setRiskModalId(risk.id)}
                  >
                    <RiskPill level={risk.riskLevel} />
                    {risk.verdict === 'needs_human' && <span className="risk-row-verdict">needs_human</span>}
                    <span className="risk-row-copy">
                      <strong>{risk.clauseLabel} · {risk.title}</strong>
                      <span>{risk.description}</span>
                    </span>
                    <ChevronRight size={17} className="risk-row-chevron" />
                  </button>
                ))}
              </div>
            )}

            <div className="risk-card-foot">
              <span>已按风险等级从高到低排序</span>
              {filteredRisks.length > 5 && (
                <button type="button" className="link-with-arrow" onClick={() => setExpanded((v) => !v)}>
                  {expanded ? '收起列表' : `查看全部 ${filteredRisks.length} 条`} <ArrowRight size={14} />
                </button>
              )}
            </div>
          </section>

          {/* Suggestions */}
          <section className="card suggestions-card">
            <div className="suggestions-head">
              <div className="suggestions-title-row">
                <div className="suggestions-title">
                  <Sparkles size={18} />
                  <h2>AI 修改建议</h2>
                </div>
                {detail.suggestions.length > 2 && (
                  <button type="button" className="link-with-arrow" onClick={() => setSuggestionsOpen(true)}>
                    查看全部 {detail.suggestions.length} 条 <ArrowRight size={14} />
                  </button>
                )}
              </div>
              {detail.suggestions.length > 0 && (
                <p className="suggestions-sub">
                  {detail.suggestions.length > 2
                    ? `优先处理以下 2 条建议，可直接替换条款并同步至审查报告${detail.adoptedCount > 0 ? `（已采纳 ${detail.adoptedCount} 条）` : ''}。`
                    : '可直接采纳建议，替换条款并同步至审查报告。'}
                </p>
              )}
            </div>

            {topSuggestions.length === 0 ? (
              <EmptyState
                icon={<CheckCircle2 size={24} />}
                title="暂无需要修改的条款"
                description="本次审查未生成修改建议，合同条款可进入常规审批流程。"
              />
            ) : (
              <div className="suggestion-list">
                {topSuggestions.map((sug) => (
                  <div className={`suggestion-item ${sug.adopted ? 'is-adopted' : ''}`} key={sug.id}>
                    <span className="suggestion-no">{sug.itemNo}</span>
                    <div className="suggestion-copy">
                      <strong>{sug.title}</strong>
                      <p>{sug.content}</p>
                    </div>
                    <button
                      type="button"
                      className={`adopt-btn ${sug.adopted ? 'is-adopted' : ''}`}
                      onClick={() => adoptSuggestion(sug.id, !sug.adopted)}
                      disabled={adoptingId === sug.id}
                    >
                      {adoptingId === sug.id ? <Spinner size={13} /> : sug.adopted ? <Check size={14} /> : null}
                      {sug.adopted ? '已采纳' : '采纳'}
                    </button>
                  </div>
                ))}
              </div>
            )}
            {detail.suggestions.length > 2 && (
              <button type="button" className="suggestions-mobile-all link-with-arrow" onClick={() => setSuggestionsOpen(true)}>
                查看全部 {detail.suggestions.length} 条建议 <ArrowRight size={14} />
              </button>
            )}
          </section>
        </div>

        <aside className="detail-side">
          {/* Score */}
          <section className={`card score-card score-${detail.riskLevel}`}>
            <ScoreRing score={detail.riskScore} riskLevel={detail.riskLevel} size={88} />
            <div className="score-copy">
              <span className="score-eyebrow">综合风险评分</span>
              <div className="score-level">
                <strong className={`level-${detail.riskLevel}`}>{summary.levelText}</strong>
                <span>{summary.suggestionText}</span>
              </div>
              <p>{summary.percentileText}</p>
              <p className="score-pending">{summary.pendingHighText}</p>
            </div>
          </section>

          {/* Risk level distribution */}
          <section className="card side-card dist-card">
            <div className="side-card-head">
              <h2>风险等级分布</h2>
              <span>{summary.total} 条</span>
            </div>
            <div className="side-dist-body">
              <DonutChart
                size={132}
                thickness={15}
                centerValue={summary.total}
                centerLabel="风险条款"
                segments={[
                  { value: summary.high, color: '#ff6b7a' },
                  { value: summary.medium, color: '#f5b24a' },
                  { value: summary.low, color: '#42d9a5' },
                ]}
              />
              <div className="side-legend">
                <div className="risk-legend-row">
                  <span><i className="legend-dot red" /> 高风险</span>
                  <strong>{summary.high}</strong>
                  <small>{percent(summary.high)}</small>
                </div>
                <div className="risk-legend-row">
                  <span><i className="legend-dot amber" /> 中风险</span>
                  <strong>{summary.medium}</strong>
                  <small>{percent(summary.medium)}</small>
                </div>
                <div className="risk-legend-row">
                  <span><i className="legend-dot green" /> 低风险</span>
                  <strong>{summary.low}</strong>
                  <small>{percent(summary.low)}</small>
                </div>
              </div>
            </div>
            <div className="side-divider" />
            <div className="side-note">
              <AlertTriangle size={14} />
              <span>{summary.concentration}</span>
            </div>
            <div className="side-compare">
              <span>风险密度 {summary.density}</span>
              <b>{summary.industryComparison}</b>
            </div>
          </section>

          {/* Risk types */}
          <section className="card side-card type-card">
            <div className="side-card-head">
              <h2>风险类型分布</h2>
              <span>按条款数</span>
            </div>
            {summary.types.length === 0 ? (
              <p className="side-empty">暂无风险类型数据</p>
            ) : (
              <div className="type-bars">
                {summary.types.map((type) => (
                  <div className="type-bar-row" key={type.name}>
                    <span>{type.name}</span>
                    <div className="type-bar-track">
                      <i
                        className={`fill-${riskColorClass(type.color)}`}
                        style={{ width: `${Math.max(8, Math.round((type.count / Math.max(1, summary.total)) * 100))}%` }}
                      />
                    </div>
                    <b>{type.count} 条</b>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Export */}
          <section className="export-card">
            <div className="export-head">
              <span className="export-icon"><FileDown size={18} /></span>
              <h2>导出审查报告</h2>
            </div>
            <p>报告包含风险摘要、条款依据与 AI 修改建议，支持 PDF / Word 双格式导出。</p>
            <div className="export-actions">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => handleDownloadReport('pdf')}
                disabled={downloading !== null}
              >
                {downloading === 'pdf' ? <Spinner size={15} /> : <Download size={16} />} 导出 PDF
              </button>
              <button
                type="button"
                className="btn btn-outline-light"
                onClick={() => handleDownloadReport('word')}
                disabled={downloading !== null}
              >
                {downloading === 'word' ? <Spinner size={15} /> : <FileText size={16} />} 导出 Word
              </button>
            </div>
            <div className="export-note">{detail.exportNote}</div>
          </section>
        </aside>
      </div>

      {activeRisk && (
        <RiskDetailModal
          risk={activeRisk}
          adoptingId={adoptingId}
          onClose={() => setRiskModalId(null)}
          onAdopt={adoptSuggestion}
        />
      )}

      {suggestionsOpen && (
        <SuggestionsModal
          suggestions={detail.suggestions}
          risks={detail.risks}
          adoptingId={adoptingId}
          onAdopt={adoptSuggestion}
          onClose={() => setSuggestionsOpen(false)}
          onOpenRisk={(riskId) => {
            setSuggestionsOpen(false)
            setRiskModalId(riskId)
          }}
          onDownload={() => handleDownloadReport('pdf')}
          downloading={downloading === 'pdf'}
        />
      )}

      {reportModalOpen && report && (
        <ReportReadyModal
          report={report}
          contractTitle={detail.title}
          downloading={downloading}
          onClose={() => setReportModalOpen(false)}
          onDownload={handleDownloadReport}
          onPreview={handlePreviewReport}
          onGoReports={() => {
            setReportModalOpen(false)
            navigate('/reports')
          }}
        />
      )}
    </div>
  )
}

function RiskDetailModal({
  risk,
  adoptingId,
  onClose,
  onAdopt,
}: {
  risk: RiskItem
  adoptingId: string | null
  onClose: () => void
  onAdopt: (suggestionId: string, next: boolean) => void
}) {
  return (
    <Modal onClose={onClose} maxWidth={780} labelledBy="risk-modal-title" className="risk-modal-panel">
      <div className="risk-modal">
        <div className="risk-modal-top">
          <RiskPill level={risk.riskLevel} />
          <span className="risk-modal-category">{risk.category}</span>
          <span className="risk-modal-verdict">结论：{risk.verdict === 'missing' ? '缺失' : risk.verdict === 'violated' ? '违反' : risk.verdict}</span>
        </div>
        <h2 id="risk-modal-title">{risk.clauseLabel} · {risk.title}</h2>
        <p className="risk-modal-desc">{risk.description}</p>

        <div className="risk-modal-section">
          <h3><FileText size={15} /> 原条款定位</h3>
          <pre className="clause-block">{risk.clauseText}</pre>
          <div className="risk-modal-meta">
            <span>对应规则：{risk.ruleTitle}</span>
            <span>规则 ID：{risk.ruleId}</span>
            <span>条款编号：{risk.clauseLabel}</span>
          </div>
        </div>

        <div className="risk-modal-section">
          <h3><ShieldCheck size={15} /> 证据链（服务端签发句柄）</h3>
          {risk.evidence.length === 0 ? (
            <div className="evidence-empty">
              该结论为缺失型判断，无支持性引文；下方负向证据记录了对候选条款的逐条排除过程。
            </div>
          ) : (
            <div className="evidence-list">
              {risk.evidence.map((ev) => (
                <div className="evidence-card" key={ev.handle}>
                  <div className="evidence-head">
                    <span className="evidence-handle">{ev.handle}</span>
                    <span>条款 {ev.clauseId}</span>
                    {ev.loc?.page && <span>第 {ev.loc.page} 页</span>}
                    <span>偏移 {ev.normalizedSpan.start}–{ev.normalizedSpan.end}</span>
                  </div>
                  <blockquote>“{ev.normalizedQuote}”</blockquote>
                  <div className="evidence-foot">
                    <span className="verified-chip"><Check size={12} /> 原文核验通过</span>
                    <span className="verified-chip subtle">归一化引文与偏移一致</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {risk.negativeEvidence && (
          <div className="risk-modal-section">
            <h3><FileCheck2 size={15} /> 负向证据（候选条款排除）</h3>
            <p className="negative-note">{risk.negativeEvidence.note}</p>
            <div className="negative-chips">
              {risk.negativeEvidence.queryFamilies.map((family) => (
                <span key={family}>{family}</span>
              ))}
              <span>{risk.negativeEvidence.fullScan ? '已全量扫描' : '候选集检索'}</span>
            </div>
            <ul className="negative-list">
              {risk.negativeEvidence.excluded.length === 0 && <li>检索范围内未命中候选条款，覆盖率满足策略要求。</li>}
              {risk.negativeEvidence.excluded.map((item) => (
                <li key={item.clauseId}>
                  <strong>{item.heading || item.clauseId}</strong>
                  <span>{item.reason}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {risk.coverage && (
          <div className="risk-modal-coverage">
            <span><i className={risk.coverage.status === 'sufficient' ? 'ok' : 'warn'} /> 覆盖状态：{risk.coverage.status === 'sufficient' ? '充分' : risk.coverage.status === 'partial' ? '部分' : '未知'}</span>
            <span>查询族：{risk.coverage.queryFamilies.join(' / ')}</span>
            <span>候选条款 {risk.coverage.candidateCount} 条</span>
            <span>{risk.coverage.fullScan ? '已执行全量扫描' : '已执行候选检索'}</span>
          </div>
        )}

        {risk.suggestion && (
          <div className="risk-modal-suggestion">
            <div className="risk-modal-suggestion-head">
              <span><Sparkles size={15} /> AI 修改建议</span>
              <button
                type="button"
                className={`btn btn-sm ${risk.suggestion.adopted ? 'btn-success-soft' : 'btn-primary'}`}
                onClick={() => risk.suggestion && onAdopt(risk.suggestion.id, !risk.suggestion.adopted)}
                disabled={adoptingId === risk.suggestion.id}
              >
                {adoptingId === risk.suggestion.id ? <Spinner size={13} /> : risk.suggestion.adopted ? <Check size={14} /> : null}
                {risk.suggestion.adopted ? '已采纳' : '采纳建议'}
              </button>
            </div>
            <p>{risk.suggestion.content}</p>
          </div>
        )}

        <div className="modal-actions">
          <button type="button" className="btn btn-ghost" onClick={onClose}>关闭</button>
        </div>
      </div>
    </Modal>
  )
}

function SuggestionsModal({
  suggestions,
  risks,
  adoptingId,
  onAdopt,
  onClose,
  onOpenRisk,
  onDownload,
  downloading,
}: {
  suggestions: Suggestion[]
  risks: RiskItem[]
  adoptingId: string | null
  onAdopt: (suggestionId: string, next: boolean) => void
  onClose: () => void
  onOpenRisk: (riskId: string) => void
  onDownload: () => void
  downloading: boolean
}) {
  const sorted = [...suggestions].sort((a, b) => a.priority - b.priority)
  const adoptedCount = sorted.filter((s) => s.adopted).length
  return (
    <Modal onClose={onClose} maxWidth={800} labelledBy="suggestions-modal-title" className="suggestions-modal-panel">
      <div className="suggestions-modal">
        <div className="modal-eyebrow"><Sparkles size={14} /> AI 修改建议</div>
        <h2 id="suggestions-modal-title" className="modal-title">全部修改建议</h2>
        <p className="modal-subtitle">
          共 {sorted.length} 条建议，已采纳 {adoptedCount} 条。采纳后将同步更新风险条款状态与审查报告。
        </p>
        <div className="all-suggestions">
          {sorted.map((sug) => {
            const linkedRisk = risks.find((r) => r.id === sug.riskId)
            return (
              <div className={`all-suggestion ${sug.adopted ? 'is-adopted' : ''}`} key={sug.id}>
                <span className="suggestion-no">{sug.itemNo}</span>
                <div className="all-suggestion-copy">
                  <strong>{sug.title}</strong>
                  <p>{sug.content}</p>
                  {linkedRisk && (
                    <button type="button" className="inline-link" onClick={() => onOpenRisk(linkedRisk.id)}>
                      查看 {linkedRisk.clauseLabel} 条款与证据 <ArrowRight size={12} />
                    </button>
                  )}
                </div>
                <button
                  type="button"
                  className={`adopt-btn ${sug.adopted ? 'is-adopted' : ''}`}
                  onClick={() => onAdopt(sug.id, !sug.adopted)}
                  disabled={adoptingId === sug.id}
                >
                  {adoptingId === sug.id ? <Spinner size={13} /> : sug.adopted ? <Check size={14} /> : null}
                  {sug.adopted ? '已采纳' : '采纳'}
                </button>
              </div>
            )
          })}
        </div>
        <div className="modal-actions">
          <button type="button" className="btn btn-ghost" onClick={onClose}>关闭</button>
          <button type="button" className="btn btn-primary" onClick={onDownload} disabled={downloading}>
            {downloading ? <Spinner size={15} /> : <Download size={15} />} 导出 PDF 报告
          </button>
        </div>
      </div>
    </Modal>
  )
}

function ReportReadyModal({
  report,
  contractTitle,
  downloading,
  onClose,
  onDownload,
  onPreview,
  onGoReports,
}: {
  report: ReportItem
  contractTitle: string
  downloading: DownloadFormat | 'contract' | null
  onClose: () => void
  onDownload: (format: DownloadFormat) => void
  onPreview: (format: DownloadFormat) => void
  onGoReports: () => void
}) {
  return (
    <Modal onClose={onClose} maxWidth={560} labelledBy="report-modal-title">
      <div className="report-ready">
        <div className="done-badge"><CheckCircle2 size={30} /></div>
        <h2 id="report-modal-title" className="modal-title centered">审查报告已生成</h2>
        <p className="modal-subtitle centered">{report.title}</p>
        <div className="report-ready-card">
          <div>
            <span>报告编号</span>
            <strong>{report.contractCode} · {report.id.toUpperCase()}</strong>
          </div>
          <div>
            <span>综合风险评分</span>
            <strong>{report.score} / 100</strong>
          </div>
          <div>
            <span>合同名称</span>
            <strong>{contractTitle}</strong>
          </div>
          <div>
            <span>生成状态</span>
            <strong>{report.status}</strong>
          </div>
        </div>
        <div className="report-ready-hint">
          报告包含风险摘要、条款依据、证据句柄、负向证据与 AI 修改建议，可离线打开或打印归档。
        </div>
        <div className="report-ready-actions">
          <button type="button" className="btn btn-primary btn-lg" onClick={() => onDownload('pdf')} disabled={downloading !== null}>
            {downloading === 'pdf' ? <Spinner size={15} /> : <Download size={15} />} 下载 PDF
          </button>
          <button type="button" className="btn btn-ghost btn-lg" onClick={() => onDownload('word')} disabled={downloading !== null}>
            {downloading === 'word' ? <Spinner size={15} /> : <FileText size={15} />} 下载 Word
          </button>
        </div>
        <div className="report-ready-links">
          <button type="button" onClick={() => onPreview('html')}>预览 HTML 报告</button>
          <span>·</span>
          <button type="button" onClick={onGoReports}>前往报告中心</button>
        </div>
      </div>
    </Modal>
  )
}
