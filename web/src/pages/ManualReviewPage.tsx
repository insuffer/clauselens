import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, ClipboardCheck, Clock3, FileText, RefreshCw, UserCheck } from 'lucide-react'
import { EmptyState, PageHeader, Spinner } from '../components/ui'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api, formatError } from '../lib/api'
import type { ManualReviewItem, ManualReviewStatus, ManualReviewVerdict } from '../types'

type StatusFilter = 'all' | ManualReviewStatus

const STATUS_LABELS: Record<ManualReviewStatus, string> = {
  pending: '待认领',
  in_review: '复核中',
  resolved: '已解决',
}

const VERDICT_LABELS: Record<ManualReviewVerdict, string> = {
  violated: '存在风险（violated）',
  ok: '符合要求（ok）',
  missing: '条款缺失（missing）',
}

const REASON_LABELS: Record<string, string> = {
  budget_exhausted: '预算耗尽',
  insufficient_evidence: '证据不足',
  ambiguous_rule: '规则含义不清',
  conflicting_clauses: '条款冲突',
  verifier_rejected: '证据校验未通过',
  critic_downgraded: 'Critic 复核降级',
  critic_failed: 'Critic 复核失败',
  manual_only: '仅人工复核规则',
  parse_incomplete: '解析不完整',
}

function reasonLabel(code?: string | null): string {
  if (!code) return '未附原因码'
  return REASON_LABELS[code] ? `${REASON_LABELS[code]} · ${code}` : code
}

function ReviewCard({
  item,
  canReview,
  onChanged,
}: {
  item: ManualReviewItem
  canReview: boolean
  onChanged: () => Promise<void>
}) {
  const navigate = useNavigate()
  const { pushToast } = useToast()
  const [note, setNote] = useState(item.note || '')
  const [verdict, setVerdict] = useState<ManualReviewVerdict>('violated')
  const [busy, setBusy] = useState<string | null>(null)

  useEffect(() => {
    setNote(item.note || '')
  }, [item.note])

  const runAction = async (key: string, fn: () => Promise<void>) => {
    if (busy) return
    setBusy(key)
    try {
      await fn()
      await onChanged()
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setBusy(null)
    }
  }

  const handleClaim = () =>
    runAction('claim', async () => {
      await api.claimManualReview(item.id)
      pushToast('已认领该人工复核项。', 'success')
    })

  const handleSaveNote = () =>
    runAction('note', async () => {
      await api.updateManualReview(item.id, note)
      pushToast('复核备注已保存。', 'success')
    })

  const handleResolve = () =>
    runAction('resolve', async () => {
      await api.resolveManualReview(item.id, verdict, note)
      pushToast(`复核结论已写回风险条款：${VERDICT_LABELS[verdict]}。`, 'success')
    })

  return (
    <article className="card manual-review-card">
      <div className="manual-review-main">
        <div className="manual-review-head">
          <button type="button" className="manual-review-contract" onClick={() => navigate(`/tasks/${item.contractId}`)}>
            <FileText size={15} />
            <span>
              <strong>{item.contractTitle || '未命名合同'}</strong>
              <small>{item.contractCode || item.contractId}</small>
            </span>
          </button>
          <span className={`manual-review-status status-${item.status}`}>
            <i aria-hidden="true" />
            {STATUS_LABELS[item.status]}
          </span>
        </div>
        <div className="manual-review-rule">
          <h3>{item.ruleTitle || item.ruleId}</h3>
          <code>{item.ruleId}</code>
        </div>
        <div className="manual-review-meta">
          <span>原因：{reasonLabel(item.reasonCode)}</span>
          <span>经办人：{item.assignee || '未认领'}</span>
          <span>创建：{item.createdAt}</span>
          {item.resolvedVerdict && <span>结论：{VERDICT_LABELS[item.resolvedVerdict]}</span>}
        </div>
        {item.note && item.status === 'resolved' && (
          <p className="manual-review-note-readonly">复核备注：{item.note}</p>
        )}
      </div>

      {canReview && item.status !== 'resolved' && (
        <div className="manual-review-actions">
          <div className="manual-review-action-row">
            <button type="button" className="btn btn-ghost btn-sm" onClick={handleClaim} disabled={busy !== null}>
              {busy === 'claim' ? <Spinner size={13} /> : <UserCheck size={14} />}
              {item.assignee ? '重新认领' : '认领任务'}
            </button>
            <span className="manual-review-assignee">{item.assignee ? `当前：${item.assignee}` : '尚未认领'}</span>
          </div>
          <label className="manual-review-note-field">
            <span>复核备注</span>
            <textarea
              value={note}
              onChange={(event) => setNote(event.target.value)}
              rows={2}
              maxLength={2000}
              placeholder="记录核对依据、条款定位或与业务确认结果（仅本地保存）"
            />
          </label>
          <div className="manual-review-action-row">
            <button type="button" className="btn btn-ghost btn-sm" onClick={handleSaveNote} disabled={busy !== null}>
              {busy === 'note' ? <Spinner size={13} /> : null}
              保存备注
            </button>
            <select
              className="manual-review-verdict"
              value={verdict}
              onChange={(event) => setVerdict(event.target.value as ManualReviewVerdict)}
              aria-label="复核结论"
            >
              <option value="violated">{VERDICT_LABELS.violated}</option>
              <option value="ok">{VERDICT_LABELS.ok}</option>
              <option value="missing">{VERDICT_LABELS.missing}</option>
            </select>
            <button type="button" className="btn btn-primary btn-sm" onClick={handleResolve} disabled={busy !== null}>
              {busy === 'resolve' ? <Spinner size={13} /> : <CheckCircle2 size={14} />}
              提交结论
            </button>
          </div>
        </div>
      )}
    </article>
  )
}

export default function ManualReviewPage() {
  const { user } = useAuth()
  const [items, setItems] = useState<ManualReviewItem[]>([])
  const [status, setStatus] = useState<StatusFilter>('all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const canReview = user?.permissionRole === 'admin' || user?.permissionRole === 'reviewer'

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const res = await api.manualReviews()
      setItems(res.items)
    } catch (err) {
      setError(formatError(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const counts = useMemo(
    () => ({
      all: items.length,
      pending: items.filter((item) => item.status === 'pending').length,
      in_review: items.filter((item) => item.status === 'in_review').length,
      resolved: items.filter((item) => item.status === 'resolved').length,
    }),
    [items],
  )

  const visibleItems = useMemo(
    () => (status === 'all' ? items : items.filter((item) => item.status === status)),
    [items, status],
  )

  const tabs: { key: StatusFilter; label: string; count: number }[] = [
    { key: 'all', label: '全部', count: counts.all },
    { key: 'pending', label: '待认领', count: counts.pending },
    { key: 'in_review', label: '复核中', count: counts.in_review },
    { key: 'resolved', label: '已解决', count: counts.resolved },
  ]

  return (
    <div className="page manual-review-page">
      <PageHeader
        title="待人工复核"
        subtitle="Agent 预算耗尽、证据不足或规则要求人工判断的条款会进入此队列；认领、备注与最终结论均写入本地审计，并回写对应风险结论。"
        actions={
          <button type="button" className="btn btn-ghost" onClick={() => load()}>
            <RefreshCw size={15} /> 刷新
          </button>
        }
      />

      <div className="summary-tile-grid four">
        <div className="card summary-tile">
          <span className="summary-tile-icon tone-cyan"><ClipboardCheck size={18} /></span>
          <div><span>全部复核项</span><strong>{counts.all}<small>项</small></strong></div>
        </div>
        <div className="card summary-tile">
          <span className="summary-tile-icon tone-amber"><Clock3 size={18} /></span>
          <div><span>待认领</span><strong>{counts.pending}<small>项</small></strong></div>
        </div>
        <div className="card summary-tile">
          <span className="summary-tile-icon tone-purple"><UserCheck size={18} /></span>
          <div><span>复核中</span><strong>{counts.in_review}<small>项</small></strong></div>
        </div>
        <div className="card summary-tile">
          <span className="summary-tile-icon tone-green"><CheckCircle2 size={18} /></span>
          <div><span>已解决</span><strong>{counts.resolved}<small>项</small></strong></div>
        </div>
      </div>

      <section className="card filter-card">
        <div className="segmented-filter" role="group" aria-label="复核状态筛选">
          {tabs.map((tab) => (
            <button
              key={tab.key}
              type="button"
              className={status === tab.key ? 'is-active' : ''}
              onClick={() => setStatus(tab.key)}
            >
              {tab.label} {tab.count}
            </button>
          ))}
        </div>
        {!canReview && <span className="manual-review-readonly">当前账号为只读角色，仅可查看队列。</span>}
      </section>

      {error ? (
        <div className="card inline-error">
          <AlertTriangle size={18} />
          <span>{error}</span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => load()}>
            <RefreshCw size={14} /> 重试
          </button>
        </div>
      ) : loading && items.length === 0 ? (
        <div className="card table-loading"><Spinner size={18} /> 正在加载人工复核队列…</div>
      ) : visibleItems.length === 0 ? (
        <EmptyState
          icon={<ClipboardCheck size={24} />}
          title={status === 'all' ? '暂无待人工复核项' : '当前筛选下没有复核项'}
          description="当 Agent 出现预算耗尽、证据不足或需要人工判断的规则时，会自动在此生成复核项。"
        />
      ) : (
        <div className="manual-review-list">
          {visibleItems.map((item) => (
            <ReviewCard key={item.id} item={item} canReview={canReview} onChanged={load} />
          ))}
        </div>
      )}
    </div>
  )
}
