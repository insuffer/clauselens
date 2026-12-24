import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  ClipboardPaste,
  FileText,
  RotateCcw,
  ScanText,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  X,
} from 'lucide-react'
import Modal from './Modal'
import { ScoreRing } from './Charts'
import { Spinner } from './ui'
import { ApiError, api, formatError } from '../lib/api'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import type { ReviewPrefill } from '../context/ReviewModalContext'
import type { ReviewMode, ReviewResponse } from '../types'

export type ReviewModalTab = 'file' | 'paste'

interface ReviewModalProps {
  initialTab: ReviewModalTab
  prefill: ReviewPrefill
  onClose: () => void
}

const ACCEPT_EXT = ['pdf', 'docx', 'txt', 'md', 'markdown']
const MAX_BYTES = 50 * 1024 * 1024

const STEPS = [
  { label: '解析文档结构与条款树', icon: ScanText },
  { label: '按审查清单执行 10 条规则', icon: Sparkles },
  { label: '核验证据句柄与负向证据覆盖', icon: ShieldCheck },
  { label: '生成风险评分与修改建议', icon: FileText },
]

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}

export default function ReviewModal({ initialTab, prefill, onClose }: ReviewModalProps) {
  const navigate = useNavigate()
  const { refreshUser } = useAuth()
  const { pushToast } = useToast()
  const [tab, setTab] = useState<ReviewModalTab>(prefill.text ? 'paste' : initialTab)
  const [engine, setEngine] = useState<ReviewMode>('deterministic')
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState(prefill.title || '')
  const [counterparty, setCounterparty] = useState(prefill.counterparty || '')
  const [text, setText] = useState(prefill.text || '')
  const [dragOver, setDragOver] = useState(false)
  const [fileError, setFileError] = useState<string | null>(null)
  const [phase, setPhase] = useState<'form' | 'processing' | 'done' | 'error'>('form')
  const [step, setStep] = useState(0)
  const [progress, setProgress] = useState(8)
  const [result, setResult] = useState<ReviewResponse | null>(null)
  const [errorInfo, setErrorInfo] = useState<{ message: string; code?: string; pages?: number[] } | null>(null)
  const [loadingSample, setLoadingSample] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const busy = phase === 'processing'

  useEffect(() => {
    if (phase !== 'processing') return
    const stepTimer = window.setInterval(() => {
      setStep((prev) => Math.min(prev + 1, STEPS.length - 1))
    }, 420)
    const progressTimer = window.setInterval(() => {
      setProgress((prev) => Math.min(prev + 7, 94))
    }, 160)
    return () => {
      window.clearInterval(stepTimer)
      window.clearInterval(progressTimer)
    }
  }, [phase])

  const validateAndSetFile = (candidate: File | null) => {
    setFileError(null)
    if (!candidate) return
    const ext = candidate.name.split('.').pop()?.toLowerCase() || ''
    if (!ACCEPT_EXT.includes(ext)) {
      setFileError('仅支持 PDF、DOCX、TXT、Markdown 格式的合同文件，不支持旧版 .doc、图片或压缩包。')
      return
    }
    if (candidate.size > MAX_BYTES) {
      setFileError('文件超过 50MB 上限，请压缩或拆分后重新上传。')
      return
    }
    if (candidate.size === 0) {
      setFileError('该文件为空，无法解析。')
      return
    }
    setFile(candidate)
    if (!title.trim()) {
      setTitle(candidate.name.replace(/\.[^.]+$/, ''))
    }
  }

  const loadSample = async () => {
    setLoadingSample(true)
    try {
      const res = await fetch('/sample-contract.txt')
      if (!res.ok) throw new Error('sample fetch failed')
      const sample = await res.text()
      setText(sample)
      setTitle('技术开发与知识产权合同（CCL-DRR-01）')
      setCounterparty('测试技术开发方')
      setTab('paste')
    } catch {
      pushToast('示例合同加载失败，请手动粘贴合同正文。', 'error')
    } finally {
      setLoadingSample(false)
    }
  }

  const submit = async () => {
    if (busy) return
    if (tab === 'file' && !file) {
      setFileError('请先选择一份合同文件，或切换到「粘贴文本」直接输入合同正文。')
      return
    }
    if (tab === 'paste' && text.trim().length < 20) {
      setFileError('合同正文过短，请至少输入 20 个字符的合同内容。')
      return
    }
    setFileError(null)
    setPhase('processing')
    setStep(0)
    setProgress(10)
    const started = Date.now()
    try {
      const request = tab === 'file'
        ? api.createReview({ file: file as File, title: title.trim() || undefined, mode: engine })
        : api.createReview({
            text: text.trim(),
            title: title.trim() || '粘贴文本合同',
            counterparty: counterparty.trim() || undefined,
            mode: engine,
          })
      const [response] = await Promise.all([request, delay(1750)])
      const elapsed = Date.now() - started
      if (elapsed < 1750) await delay(1750 - elapsed)
      setProgress(100)
      setStep(STEPS.length)
      setResult(response)
      setPhase('done')
      await refreshUser()
      pushToast(response.message || 'AI 审查已完成。', 'success')
    } catch (error) {
      const info: { message: string; code?: string; pages?: number[] } = { message: formatError(error) }
      if (error instanceof ApiError) {
        info.code = error.code
        info.pages = error.pages
      }
      setErrorInfo(info)
      setPhase('error')
    }
  }

  const reset = () => {
    setPhase('form')
    setStep(0)
    setProgress(8)
    setResult(null)
    setErrorInfo(null)
    setFileError(null)
    setFile(null)
    setText('')
    setTitle('')
    setCounterparty('')
    setEngine('deterministic')
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const retryWithDeterministic = () => {
    setEngine('deterministic')
    setErrorInfo(null)
    setPhase('form')
  }

  const modalTitle = useMemo(() => {
    if (phase === 'done') return '审查完成'
    if (phase === 'error') return '审查未完成'
    if (phase === 'processing') return 'AI 正在审查合同'
    return '上传合同，开始 AI 审查'
  }, [phase])

  const fileSizeLabel = file ? formatBytes(file.size) : ''
  const doneContract = result?.contract
  const errorCode = errorInfo?.code
  const usedAgent = result?.mode === 'agent'
  const modelRequests = typeof result?.usage?.model_requests === 'number' ? result.usage.model_requests : null

  return (
    <Modal
      onClose={onClose}
      maxWidth={700}
      dismissible={!busy}
      showClose={!busy}
      labelledBy="review-modal-title"
      className="review-modal-panel"
    >
      <div className="review-modal">
        {phase === 'form' && (
          <>
            <div className="modal-eyebrow">
              <Sparkles size={14} /> AI 合同审查
            </div>
            <h2 id="review-modal-title" className="modal-title">{modalTitle}</h2>
            <p className="modal-subtitle">
              支持 PDF / DOCX / TXT / Markdown，单份不超过 50MB；上传后自动完成风险识别、修改建议与报告生成。
            </p>

            <div className="engine-picker">
              <div className="engine-picker-head">
                <span>审查引擎</span>
                <small>{engine === 'agent' ? '真实模型 · 逐规则 Agent' : '本地规则 · 不调用模型'}</small>
              </div>
              <div className="engine-options" role="radiogroup" aria-label="审查引擎">
                <button
                  type="button"
                  role="radio"
                  aria-checked={engine === 'deterministic'}
                  className={`engine-option ${engine === 'deterministic' ? 'is-active' : ''}`}
                  onClick={() => setEngine('deterministic')}
                >
                  <span className="engine-icon"><ShieldCheck size={16} /></span>
                  <span className="engine-copy">
                    <span className="engine-title-row">
                      <strong>离线确定性引擎</strong>
                      <em className="engine-tag">默认</em>
                    </span>
                    <small>规则引擎 + 证据核验，零模型调用，秒级完成，可复现。</small>
                  </span>
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={engine === 'agent'}
                  className={`engine-option ${engine === 'agent' ? 'is-active' : ''}`}
                  onClick={() => setEngine('agent')}
                >
                  <span className="engine-icon is-agent"><Sparkles size={16} /></span>
                  <span className="engine-copy">
                    <span className="engine-title-row">
                      <strong>AI Agent 运行时</strong>
                      <em className="engine-tag is-agent">Pydantic AI</em>
                    </span>
                    <small>每条规则独立 Agent，真实模型 + 5 工具 + 核验；耗时更长并消耗模型额度。</small>
                  </span>
                </button>
              </div>
            </div>

            <div className="modal-tabs" role="tablist" aria-label="上传方式">
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'file'}
                className={tab === 'file' ? 'is-active' : ''}
                onClick={() => { setTab('file'); setFileError(null) }}
              >
                <UploadCloud size={16} /> 上传文件
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'paste'}
                className={tab === 'paste' ? 'is-active' : ''}
                onClick={() => { setTab('paste'); setFileError(null) }}
              >
                <ClipboardPaste size={16} /> 粘贴文本
              </button>
            </div>

            {fileError && (
              <div className="form-alert error" role="alert">
                <AlertTriangle size={16} />
                <span>{fileError}</span>
              </div>
            )}

            {engine === 'agent' && (
              <div className="form-alert info">
                <Sparkles size={16} />
                <div>
                  <strong>将调用真实模型（Agent 模式）</strong>
                  <span>需要服务端已配置模型 Key 或网关，耗时与 token 消耗取决于合同长度与模型；若调用失败不会生成审查报告，可在错误页一键切回离线引擎重试。</span>
                </div>
              </div>
            )}

            {tab === 'file' ? (
              <div className="review-form">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".pdf,.docx,.txt,.md,.markdown"
                  className="sr-only"
                  onChange={(event) => validateAndSetFile(event.target.files?.[0] || null)}
                />
                {!file ? (
                  <div
                    className={`dropzone ${dragOver ? 'is-drag' : ''}`}
                    onDragOver={(event) => { event.preventDefault(); setDragOver(true) }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={(event) => {
                      event.preventDefault()
                      setDragOver(false)
                      validateAndSetFile(event.dataTransfer.files?.[0] || null)
                    }}
                    onClick={() => fileInputRef.current?.click()}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') fileInputRef.current?.click() }}
                  >
                    <span className="dropzone-icon"><UploadCloud size={26} /></span>
                    <strong>点击选择合同文件，或拖拽到此处</strong>
                    <span>支持文本型 PDF、DOCX、TXT、Markdown · 单份不超过 50MB</span>
                    <em>本版本不启用 OCR，扫描件会被明确拒绝，不会静默生成「缺失」结论</em>
                  </div>
                ) : (
                  <div className="selected-file">
                    <span className="selected-file-icon"><FileText size={22} /></span>
                    <span className="selected-file-info">
                      <strong>{file.name}</strong>
                      <small>{fileSizeLabel} · 准备进行文档解析与证据核验</small>
                    </span>
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => fileInputRef.current?.click()}>
                      更换文件
                    </button>
                    <button
                      type="button"
                      className="icon-button ghost"
                      aria-label="移除文件"
                      onClick={() => { setFile(null); if (fileInputRef.current) fileInputRef.current.value = '' }}
                    >
                      <X size={16} />
                    </button>
                  </div>
                )}

                <div className="form-grid">
                  <label className="field">
                    <span>合同名称（可选）</span>
                    <input
                      type="text"
                      value={title}
                      onChange={(event) => setTitle(event.target.value)}
                      placeholder="默认使用文件名作为合同名称"
                      maxLength={80}
                    />
                  </label>
                  <label className="field">
                    <span>合同相对方（可选）</span>
                    <input
                      type="text"
                      value={counterparty}
                      onChange={(event) => setCounterparty(event.target.value)}
                      placeholder="例如：测试技术开发方"
                      maxLength={60}
                    />
                  </label>
                </div>
                <p className="form-note">
                  <ShieldCheck size={14} /> 合同文本仅用于本次审查与报告生成，默认不向第三方远程追踪服务发送。审查结论均绑定可回链证据句柄。
                </p>
              </div>
            ) : (
              <div className="review-form">
                <div className="form-grid two">
                  <label className="field">
                    <span>合同名称（可选）</span>
                    <input
                      type="text"
                      value={title}
                      onChange={(event) => setTitle(event.target.value)}
                      placeholder="例如：技术开发与知识产权合同（CCL-DRR-01）"
                      maxLength={80}
                    />
                  </label>
                  <label className="field">
                    <span>合同相对方（可选）</span>
                    <input
                      type="text"
                      value={counterparty}
                      onChange={(event) => setCounterparty(event.target.value)}
                      placeholder="例如：测试技术开发方"
                      maxLength={60}
                    />
                  </label>
                </div>
                <div className="field">
                  <div className="field-row">
                    <label htmlFor="review-paste-text">合同正文</label>
                    <button type="button" className="link-button" onClick={loadSample} disabled={loadingSample}>
                      {loadingSample ? <Spinner size={13} /> : <Sparkles size={13} />} 载入示例合同
                    </button>
                  </div>
                  <textarea
                    id="review-paste-text"
                    value={text}
                    onChange={(event) => setText(event.target.value)}
                    placeholder="将合同正文粘贴到这里。建议保留「第X条」等条款编号，系统会据此构建条款树并核验证据位置。"
                    rows={9}
                    maxLength={200000}
                  />
                </div>
                <div className="form-note-row">
                  <span>{text.trim().length} 字符</span>
                  <span>至少 20 个字符 · 粘贴不超过 1MB（更大请用文件上传）</span>
                </div>
              </div>
            )}

            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
              <button type="button" className="btn btn-primary btn-lg" onClick={submit}>
                {engine === 'agent' ? <Sparkles size={16} /> : <ShieldCheck size={16} />}
                {engine === 'agent' ? '开始 Agent 审查' : '开始 AI 审查'}
              </button>
            </div>
          </>
        )}

        {phase === 'processing' && (
          <div className="review-processing" aria-live="polite">
            <div className="processing-visual" aria-hidden="true">
              <span className="scan-ring ring-1" />
              <span className="scan-ring ring-2" />
              <span className="scan-core"><Sparkles size={26} /></span>
              <span className="scan-line" />
            </div>
            <h2 id="review-modal-title" className="modal-title centered">
              {engine === 'agent' ? 'AI Agent 正在审查合同' : 'AI 正在审查合同'}
            </h2>
            <p className="modal-subtitle centered">
              {tab === 'file' ? file?.name : title.trim() || '粘贴文本合同'} · {engine === 'agent' ? 'Agent 模式 · 真实模型调用' : '离线确定性引擎'} · 证据契约 v0.4.1
            </p>
            <div className="processing-bar">
              <span style={{ width: `${progress}%` }} />
            </div>
            <div className="processing-steps">
              {STEPS.map((item, index) => {
                const state = index < step ? 'done' : index === step ? 'active' : 'pending'
                return (
                  <div key={item.label} className={`processing-step is-${state}`}>
                    <span className="step-icon">
                      {state === 'done' ? <Check size={14} /> : state === 'active' ? <Spinner size={14} /> : <item.icon size={14} />}
                    </span>
                    <span>{item.label}</span>
                    {state === 'done' && <small>已完成</small>}
                    {state === 'active' && <small>进行中</small>}
                  </div>
                )
              })}
            </div>
            <p className="processing-foot">
              {engine === 'agent'
                ? 'Agent 正逐条规则调用模型与工具，可能需要 1–3 分钟，请勿关闭窗口…'
                : '每条规则独立执行并生成唯一终态结论，请勿关闭窗口…'}
            </p>
          </div>
        )}

        {phase === 'done' && doneContract && (
          <div className="review-done">
            <div className="done-badge"><CheckCircle2 size={30} /></div>
            <h2 id="review-modal-title" className="modal-title centered">审查完成</h2>
            <p className="modal-subtitle centered">
              {doneContract.title} · {doneContract.code}
            </p>
            <div className="done-summary">
              <ScoreRing score={doneContract.riskScore} riskLevel={doneContract.riskLevel} size={100} />
              <div className="done-summary-main">
                <span className={`done-level level-${doneContract.riskLevel}`}>
                  {doneContract.riskSummary.levelText} · {doneContract.riskSummary.suggestionText}
                </span>
                <p>{doneContract.summary}</p>
                <div className="done-counts">
                  <span><i className="dot high" /> 高风险 <b>{doneContract.riskSummary.high}</b></span>
                  <span><i className="dot medium" /> 中风险 <b>{doneContract.riskSummary.medium}</b></span>
                  <span><i className="dot low" /> 低风险 <b>{doneContract.riskSummary.low}</b></span>
                </div>
              </div>
            </div>
            <div className="done-meta">
              <span><Sparkles size={14} /> {usedAgent ? 'AI Agent 运行时（Pydantic AI）' : '离线确定性引擎'}</span>
              {modelRequests !== null && <span><Check size={14} /> 模型请求 {modelRequests} 次</span>}
              <span><ShieldCheck size={14} /> 10 条规则全部闭合</span>
              <span><Check size={14} /> {doneContract.suggestionTotal} 条修改建议已生成</span>
              <span><Check size={14} /> 证据句柄已核验</span>
            </div>
            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={reset}>
                <RotateCcw size={15} /> 继续上传
              </button>
              <button
                type="button"
                className="btn btn-primary btn-lg"
                onClick={() => {
                  const id = doneContract.id
                  onClose()
                  navigate(`/tasks/${id}`)
                }}
              >
                查看审查报告 <ArrowRight size={16} />
              </button>
            </div>
          </div>
        )}

        {phase === 'error' && errorInfo && (
          <div className="review-error">
            <div className="error-badge"><AlertTriangle size={28} /></div>
            <h2 id="review-modal-title" className="modal-title centered">审查未完成</h2>
            <p className="modal-subtitle centered">本次任务没有生成任何风险结论，避免产生误导性报告。</p>
            <div className="form-alert error large" role="alert">
              <AlertTriangle size={17} />
              <div>
                <strong>{errorInfo.message}</strong>
                {errorInfo.pages && errorInfo.pages.length > 0 && (
                  <span>涉及页码：第 {errorInfo.pages.join('、')} 页</span>
                )}
                {errorCode === 'scanned_pdf' && (
                  <span>建议：使用文字型 PDF / Word 重新导出，或对扫描件执行 OCR 后再上传。</span>
                )}
                {engine === 'agent' && (
                  <span>Agent 模式依赖服务端模型配置与额度；可切换到离线确定性引擎重试同一份合同。</span>
                )}
              </div>
            </div>
            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={onClose}>关闭</button>
              {engine === 'agent' && (
                <button type="button" className="btn btn-ghost" onClick={retryWithDeterministic}>
                  <ShieldCheck size={15} /> 改用离线引擎重试
                </button>
              )}
              <button type="button" className="btn btn-primary" onClick={reset}>
                <RotateCcw size={15} /> 重新选择文件
              </button>
            </div>
          </div>
        )}
      </div>
    </Modal>
  )
}
