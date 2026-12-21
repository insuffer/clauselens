import { useEffect, useMemo, useState } from 'react'
import {
  ArrowRight,
  BookOpen,
  Briefcase,
  Building2,
  FileText,
  FolderKanban,
  Handshake,
  RefreshCw,
  Scale,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
} from 'lucide-react'
import Modal from '../components/Modal'
import { EmptyState, PageHeader, Spinner } from '../components/ui'
import { api, formatError } from '../lib/api'
import { useReviewModal } from '../context/ReviewModalContext'
import type { TemplateItem } from '../types'

const CATEGORY_ICONS: Record<string, typeof FileText> = {
  技术开发: FileText,
  采购: Briefcase,
  租赁: Building2,
  劳动人事: Scale,
  市场营销: Handshake,
  数据合规: ShieldCheck,
}

const CARD_TONES = ['cyan', 'blue', 'purple', 'green', 'amber', 'teal']

export default function TemplatesPage() {
  const { openReviewModal } = useReviewModal()
  const [items, setItems] = useState<TemplateItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [category, setCategory] = useState('全部')
  const [search, setSearch] = useState('')
  const [preview, setPreview] = useState<TemplateItem | null>(null)
  const [copiedId, setCopiedId] = useState<string | null>(null)

  const load = () => {
    setLoading(true)
    setError('')
    api
      .templates()
      .then((res) => setItems(res.items))
      .catch((err) => setError(formatError(err)))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
  }, [])

  const categories = useMemo(() => ['全部', ...Array.from(new Set(items.map((t) => t.category)))], [items])
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return items.filter((item) => {
      const matchCategory = category === '全部' || item.category === category
      const matchQuery = !q || item.name.toLowerCase().includes(q) || item.description.toLowerCase().includes(q) || item.tags.some((tag) => tag.toLowerCase().includes(q))
      return matchCategory && matchQuery
    })
  }, [items, category, search])

  const useTemplate = (template: TemplateItem) => {
    setPreview(null)
    openReviewModal('paste', {
      text: template.content,
      title: template.name.replace(/模板$/, '').replace(/审查清单（供应商版）$/, '采购合同'),
    })
  }

  return (
    <div className="page templates-page">
      <PageHeader
        title="模板库"
        subtitle="基于标准条款库与公开示范文本整理，选择模板即可发起一次带证据契约的 AI 审查。"
        actions={
          <button type="button" className="btn btn-primary" onClick={() => openReviewModal('file')}>
            <Upload size={16} /> 上传合同
          </button>
        }
      />

      <section className="template-hero">
        <div className="template-hero-icon"><BookOpen size={24} /></div>
        <div className="template-hero-copy">
          <span className="template-hero-eyebrow">标准条款库 v2.4 · 公开示范文本</span>
          <h2>从一份好模板开始，让审查有据可依</h2>
          <p>模板仅作为审查起点，不构成法律意见；所有模板均标注条款数、适用场景与最近更新时间，可在预览后直接发起审查。</p>
        </div>
        <div className="template-hero-stats">
          <div><strong>{items.length}</strong><span>份模板</span></div>
          <div><strong>{items.reduce((sum, item) => sum + item.clausesCount, 0)}</strong><span>条标准条款</span></div>
          <div><strong>v2.4</strong><span>条款库版本</span></div>
        </div>
      </section>

      <div className="filter-card templates-filter-card">
        <div className="filter-search">
          <Search size={16} />
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="搜索模板名称、适用场景或标签…"
            aria-label="搜索模板"
          />
        </div>
        <div className="chip-filter-row">
          {categories.map((cat) => (
            <button
              key={cat}
              type="button"
              className={`chip-filter ${category === cat ? 'is-active' : ''}`}
              onClick={() => setCategory(cat)}
            >
              {cat}
              <span>{cat === '全部' ? items.length : items.filter((t) => t.category === cat).length}</span>
            </button>
          ))}
        </div>
      </div>

      {error ? (
        <div className="inline-error card">
          <span>{error}</span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={load}><RefreshCw size={14} /> 重试</button>
        </div>
      ) : loading ? (
        <div className="template-grid">
          {[0, 1, 2, 3, 4, 5].map((i) => <div className="skeleton-block template-skeleton" key={i} />)}
        </div>
      ) : filtered.length === 0 ? (
        <div className="card">
          <EmptyState
            icon={<FolderKanban size={24} />}
            title="没有找到匹配的模板"
            description="尝试更换分类或缩短搜索关键词，也可以直接上传合同发起审查。"
            action={<button type="button" className="btn btn-primary" onClick={() => { setCategory('全部'); setSearch('') }}>清除筛选</button>}
          />
        </div>
      ) : (
        <div className="template-grid">
          {filtered.map((template) => {
            const Icon = CATEGORY_ICONS[template.category] || FileText
            const tone = CARD_TONES[items.findIndex((t) => t.id === template.id) % CARD_TONES.length]
            return (
              <article className="card template-card" key={template.id}>
                <div className="template-card-top">
                  <span className={`template-icon tone-${tone}`}><Icon size={20} /></span>
                  <span className="template-category">{template.category}</span>
                </div>
                <h3>{template.name}</h3>
                <p className="template-desc">{template.description}</p>
                <div className="template-tags">
                  {template.tags.slice(0, 3).map((tag) => <span key={tag}>{tag}</span>)}
                </div>
                <div className="template-meta">
                  <span><strong>{template.clausesCount}</strong> 条条款</span>
                  <span><strong>{template.usageCount}</strong> 次使用</span>
                  <span>更新于 {template.updatedAt}</span>
                </div>
                <div className="template-actions">
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => setPreview(template)}>
                    <BookOpen size={14} /> 预览模板
                  </button>
                  <button type="button" className="btn btn-primary btn-sm" onClick={() => useTemplate(template)}>
                    <Sparkles size={14} /> 使用模板
                  </button>
                </div>
              </article>
            )
          })}
        </div>
      )}

      {preview && (
        <Modal onClose={() => setPreview(null)} maxWidth={820} labelledBy="template-preview-title" className="template-modal-panel">
          <div className="template-modal">
            <div className="template-modal-top">
              <span className="template-category">{preview.category}</span>
              <span className="template-version">标准条款库 v2.4</span>
            </div>
            <h2 id="template-preview-title" className="modal-title">{preview.name}</h2>
            <p className="modal-subtitle">{preview.description}</p>
            <div className="template-modal-meta">
              <span><strong>{preview.clausesCount}</strong> 条标准条款</span>
              <span><strong>{preview.usageCount}</strong> 次使用</span>
              <span>最近更新 {preview.updatedAt}</span>
            </div>
            <pre className="template-content">{preview.content}</pre>
            <div className="modal-actions template-modal-actions">
              <button
                type="button"
                className="btn btn-ghost"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(preview.content)
                    setCopiedId(preview.id)
                    window.setTimeout(() => setCopiedId(null), 1800)
                  } catch {
                    setCopiedId(null)
                  }
                }}
              >
                {copiedId === preview.id ? '已复制模板正文' : '复制正文'}
              </button>
              <button type="button" className="btn btn-primary" onClick={() => useTemplate(preview)}>
                <Sparkles size={15} /> 使用该模板发起审查 <ArrowRight size={15} />
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  )
}
