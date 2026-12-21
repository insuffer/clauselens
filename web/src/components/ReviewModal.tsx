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
import type { ReviewResponse } from '../types'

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
      setTitle('软件开发与技术服务合同')
      setCounterparty('云枢软件有限公司')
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
        ? api.createReview({ file: file as File, title: title.trim() || undefined })
        : api.createReview({
            text: text.trim(),
            title: title.trim() || '粘贴文本合同',
            counterparty: counterparty.trim() || undefined,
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
    if (fileInputRef.current) fileInputRef.current.value = ''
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
                      placeholder="例如：云枢软件有限公司"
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
                      placeholder="例如：软件开发与技术服务合同"
                      maxLength={80}
                    />
                  </label>
                  <label className="field">
                    <span>合同相对方（可选）</span>
                    <input
                      type="text"
                      value={counterparty}
                      onChange={(event) => setCounterparty(event.target.value)}
                      placeholder="例如：云枢软件有限公司"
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
                  <span>至少 20 个字符 · 单份不超过 50MB</span>
                </div>
              </div>
            )}

            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
              <button type="button" className="btn btn-primary btn-lg" onClick={submit}>
                <Sparkles size={16} /> 开始 AI 审查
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
            <h2 id="review-modal-title" className="modal-title centered">AI 正在审查合同</h2>
            <p className="modal-subtitle centered">
              {tab === 'file' ? file?.name : title.trim() || '粘贴文本合同'} · 证据契约 v0.4.1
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
            <p className="processing-foot">每条规则独立执行并生成唯一终态结论，请勿关闭窗口…</p>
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
              </div>
            </div>
            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={onClose}>关闭</button>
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
