import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  FileCheck2,
  Filter,
  RefreshCw,
  Scale,
  Search,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { EmptyState, PageHeader, RiskPill, Spinner, Toggle } from '../components/ui'
import { api, formatError } from '../lib/api'
import { useToast } from '../context/ToastContext'
import type { RiskLevel, RuleItem, RulesResponse } from '../types'

const CATEGORY_LABELS: Record<string, string> = {
  payment: '付款结算',
  termination: '解除与终止',
  liability: '违约责任',
  confidentiality: '保密义务',
  ip: '知识产权',
  acceptance: '验收交付',
  dispute: '争议解决',
  'governing-law': '适用法律',
}

const CATEGORY_TONES: Record<string, string> = {
  payment: 'cyan',
  termination: 'amber',
  liability: 'red',
  confidentiality: 'purple',
  ip: 'blue',
  acceptance: 'teal',
  dispute: 'green',
  'governing-law': 'slate',
}

const TYPE_LABELS: Record<string, string> = {
  numeric_bound: '数值边界',
  assertion: '语义断言',
  prohibition: '禁止性排查',
  manual_only: '人工复核',
}

function checkSummary(rule: RuleItem): string {
  const check = rule.check
  if (check.type === 'numeric_bound') {
    return `${check.field || '数值'} ${check.op || ''} ${check.value ?? ''} ${check.unit || ''}`.trim()
  }
  return check.statement || rule.description || rule.title
}

function onMissingSummary(rule: RuleItem): string {
  if (rule.checkType === 'prohibition') return '未发现反例时判 ok，必须提交负向证据覆盖候选集'
  if (rule.checkType === 'manual_only') return '不自动判定，直接生成 needs_human(manual_only)'
  if (rule.onMissing === 'violated') return '缺失时判 violated，必须提交负向证据'
  return '缺失时判 missing，必须提交负向证据覆盖候选集'
}

export default function RulesPage() {
  const { pushToast } = useToast()
  const [data, setData] = useState<RulesResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [category, setCategory] = useState('all')
  const [risk, setRisk] = useState<'all' | RiskLevel>('all')
  const [search, setSearch] = useState('')
  const [togglingId, setTogglingId] = useState<string | null>(null)

  const load = () => {
    setLoading(true)
    setError('')
    api
      .rules()
      .then((res) => setData(res))
      .catch((err) => setError(formatError(err)))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
  }, [])

  const toggle = async (rule: RuleItem, enabled: boolean) => {
    if (!data || togglingId) return
    setTogglingId(rule.id)
    try {
      await api.toggleRule(rule.id, enabled)
      setData({
        ...data,
        items: data.items.map((item) => (item.id === rule.id ? { ...item, enabled } : item)),
      })
      pushToast(enabled ? `已启用规则「${rule.title}」，将在下一次审查中生效。` : `已停用规则「${rule.title}」，下一次审查将跳过该规则。`, enabled ? 'success' : 'info')
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setTogglingId(null)
    }
  }

  const categories = useMemo(() => {
    if (!data) return []
    return Array.from(new Set(data.items.map((item) => item.category)))
  }, [data])

  const filtered = useMemo(() => {
    if (!data) return []
    const q = search.trim().toLowerCase()
    return data.items.filter((item) => {
      const matchCategory = category === 'all' || item.category === category
      const matchRisk = risk === 'all' || item.risk === risk
      const hay = `${item.title} ${item.description} ${item.id} ${item.searchHints.keywords.join(' ')}`.toLowerCase()
      return matchCategory && matchRisk && (!q || hay.includes(q))
    })
  }, [data, category, risk, search])

  const enabledCount = data?.items.filter((r) => r.enabled).length ?? 0
  const highCount = data?.items.filter((r) => r.risk === 'high').length ?? 0
  const fullScanCount = data?.items.filter((r) => r.coveragePolicy?.requireFullScanForMissing).length ?? 0

  return (
    <div className="page rules-page">
      <PageHeader
        title="风险规则库"
        subtitle="每条规则是一个原子检查，独立执行并产出唯一终态结论；代码负责覆盖策略、负向证据与数值比较，模型只负责语义判断。"
        actions={
          <span className="library-version-chip">
            <ShieldCheck size={15} /> 标准条款库 v2.4
          </span>
        }
      />

      {error ? (
        <div className="inline-error card">
          <AlertTriangle size={18} />
          <span>{error}</span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={load}><RefreshCw size={14} /> 重试</button>
        </div>
      ) : loading || !data ? (
        <div className="rule-grid">
          {[0, 1, 2, 3].map((i) => <div className="skeleton-block rule-skeleton" key={i} />)}
        </div>
      ) : (
        <>
          <section className="card playbook-card">
            <div className="playbook-main">
              <span className="playbook-icon"><Scale size={24} /></span>
              <div>
                <div className="playbook-eyebrow">
                  <span>当前审查清单</span>
                  <code>{data.playbookId}</code>
                </div>
                <h2>{data.playbookTitle}</h2>
                <p>
                  规则来源为公开审查清单与示范文本整理，不包含企业保密内容。Playbook 校验通过并计算 SHA-256：
                  <code>{data.sha256.slice(0, 16)}…</code>
                </p>
              </div>
            </div>
            <div className="playbook-stats">
              <div><span>规则总数</span><strong>{data.total}<small>条</small></strong></div>
              <div><span>已启用</span><strong className="green">{enabledCount}<small>条</small></strong></div>
              <div><span>高风险规则</span><strong className="red">{highCount}<small>条</small></strong></div>
              <div><span>需要全量扫描</span><strong className="cyan">{fullScanCount}<small>条</small></strong></div>
            </div>
          </section>

          <section className="card filter-card rules-filter-card">
            <div className="filter-search">
              <Search size={16} />
              <input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="搜索规则名称、ID 或检索关键词…"
                aria-label="搜索规则"
              />
            </div>
            <div className="segmented-filter" role="group" aria-label="按风险等级筛选">
              {(['all', 'high', 'medium', 'low'] as const).map((key) => (
                <button key={key} type="button" className={risk === key ? 'is-active' : ''} onClick={() => setRisk(key)}>
                  {key === 'all' ? '全部风险' : key === 'high' ? '高风险' : key === 'medium' ? '中风险' : '低风险'}
                </button>
              ))}
            </div>
          </section>

          <div className="chip-filter-row rules-category-row">
            <button type="button" className={`chip-filter ${category === 'all' ? 'is-active' : ''}`} onClick={() => setCategory('all')}>
              全部类别 <span>{data.items.length}</span>
            </button>
            {categories.map((cat) => (
              <button key={cat} type="button" className={`chip-filter ${category === cat ? 'is-active' : ''}`} onClick={() => setCategory(cat)}>
                {CATEGORY_LABELS[cat] || cat}
                <span>{data.items.filter((r) => r.category === cat).length}</span>
              </button>
            ))}
          </div>

          {filtered.length === 0 ? (
            <div className="card">
              <EmptyState
                icon={<Filter size={24} />}
                title="没有符合条件的规则"
                description="尝试调整风险等级、类别或搜索关键词。"
                action={<button type="button" className="btn btn-primary" onClick={() => { setCategory('all'); setRisk('all'); setSearch('') }}>清除筛选</button>}
              />
            </div>
          ) : (
            <div className="rule-grid">
              {filtered.map((rule, index) => {
                const tone = CATEGORY_TONES[rule.category] || 'slate'
                const originalIndex = data.items.findIndex((item) => item.id === rule.id)
                return (
                  <article className={`card rule-card ${rule.enabled ? '' : 'is-disabled'}`} key={rule.id}>
                    <div className="rule-card-head">
                      <div className="rule-title-wrap">
                        <span className={`rule-index tone-${tone}`}>R{String(originalIndex + 1).padStart(2, '0')}</span>
                        <div>
                          <h3>{rule.title}</h3>
                          <div className="rule-badges">
                            <RiskPill level={rule.risk} />
                            <span className={`rule-type-chip tone-${tone}`}>{TYPE_LABELS[rule.checkType] || rule.checkType}</span>
                            <span className="rule-category-chip">{CATEGORY_LABELS[rule.category] || rule.category}</span>
                          </div>
                        </div>
                      </div>
                      <div className="rule-toggle-wrap" title={rule.enabled ? '停用规则' : '启用规则'}>
                        {togglingId === rule.id && <Spinner size={13} />}
                        <Toggle checked={rule.enabled} onChange={(value) => toggle(rule, value)} label={`启用规则 ${rule.title}`} />
                      </div>
                    </div>

                    <p className="rule-desc">{rule.description}</p>

                    <div className="rule-check-box">
                      <div className="rule-check-row">
                        <span className="rule-check-label"><Sparkles size={13} /> 检查内容</span>
                        <strong>{checkSummary(rule)}</strong>
                      </div>
                      <div className="rule-check-row">
                        <span className="rule-check-label"><FileCheck2 size={13} /> 缺失 / 无反例处理</span>
                        <span>{onMissingSummary(rule)}</span>
                      </div>
                      {rule.coveragePolicy && (
                        <div className="rule-check-row">
                          <span className="rule-check-label"><Database size={13} /> 覆盖策略</span>
                          <span>
                            至少 {rule.coveragePolicy.minQueryFamilies} 个查询族
                            {rule.coveragePolicy.requireFullScanForMissing ? ' · 缺失结论须全量扫描可索引条款' : ' · 候选集检索'}
                          </span>
                        </div>
                      )}
                    </div>

                    <div className="rule-hints">
                      {rule.searchHints.keywords.slice(0, 6).map((keyword) => <span key={keyword}>{keyword}</span>)}
                      {rule.searchHints.keywords.length > 6 && <span>+{rule.searchHints.keywords.length - 6}</span>}
                    </div>

                    <div className="rule-card-foot">
                      <code className="rule-id">{rule.id}</code>
                      <div className="rule-foot-meta">
                        <span>来源：{rule.source}</span>
                        <span className="rule-hits"><CheckCircle2 size={13} /> 近 30 天命中 {rule.hitCount} 次</span>
                      </div>
                    </div>
                  </article>
                )
              })}
            </div>
          )}
        </>
      )}
    </div>
  )
}
