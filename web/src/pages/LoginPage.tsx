import { useEffect, useState, type FormEvent } from 'react'
import { Navigate, useNavigate } from 'react-router-dom'
import {
  ArrowRight,
  Building2,
  CheckCircle2,
  ChevronRight,
  Eye,
  EyeOff,
  FileText,
  LockKeyhole,
  Mail,
  ShieldCheck,
  Sparkles,
  Upload,
} from 'lucide-react'
import Brand from '../components/Brand'
import Modal from '../components/Modal'
import { Spinner } from '../components/ui'
import { api, formatError } from '../lib/api'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'

type LoginTab = 'password' | 'code'
type AuxModal = 'demo' | 'forgot' | 'sso' | null

const DEMO_ACCOUNT = 'lin.zhiyuan@xinghe-tech.cn'
const DEMO_PASSWORD = 'hengqi2025'

export default function LoginPage() {
  const { user, initializing, login, loginWithCode } = useAuth()
  const { pushToast } = useToast()
  const navigate = useNavigate()
  const [tab, setTab] = useState<LoginTab>('password')
  const [account, setAccount] = useState(DEMO_ACCOUNT)
  const [password, setPassword] = useState(DEMO_PASSWORD)
  const [showPassword, setShowPassword] = useState(false)
  const [remember, setRemember] = useState(true)
  const [code, setCode] = useState('')
  const [countdown, setCountdown] = useState(0)
  const [sendingCode, setSendingCode] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [auxModal, setAuxModal] = useState<AuxModal>(null)

  useEffect(() => {
    if (countdown <= 0) return
    const timer = window.setInterval(() => setCountdown((v) => Math.max(0, v - 1)), 1000)
    return () => window.clearInterval(timer)
  }, [countdown])

  if (!initializing && user) {
    return <Navigate to="/" replace />
  }

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (loading) return
    setError('')
    if (!account.trim()) {
      setError('请输入邮箱或手机号。')
      return
    }
    if (tab === 'password' && !password) {
      setError('请输入登录密码。')
      return
    }
    if (tab === 'code' && code.trim().length < 4) {
      setError('请输入短信或邮箱验证码。')
      return
    }
    setLoading(true)
    try {
      if (tab === 'password') {
        const logged = await login(account.trim(), password, remember)
        pushToast(`欢迎回来，${logged.name}。`, 'success')
      } else {
        const logged = await loginWithCode(account.trim(), code.trim())
        pushToast(`欢迎回来，${logged.name}。`, 'success')
      }
      navigate('/', { replace: true })
    } catch (err) {
      setError(formatError(err))
    } finally {
      setLoading(false)
    }
  }

  const handleSendCode = async () => {
    if (sendingCode || countdown > 0) return
    setError('')
    if (!account.trim()) {
      setError('请先输入邮箱或手机号，再获取验证码。')
      return
    }
    setSendingCode(true)
    try {
      const res = await api.sendCode(account.trim())
      if (res.demoCode) setCode(res.demoCode)
      setCountdown(60)
      pushToast(res.message || '验证码已发送。', 'info')
    } catch (err) {
      setError(formatError(err))
    } finally {
      setSendingCode(false)
    }
  }

  const fillDemo = () => {
    setTab('password')
    setAccount(DEMO_ACCOUNT)
    setPassword(DEMO_PASSWORD)
    setError('')
  }

  return (
    <div className="login-page">
      <section className="login-left">
        <div className="login-orbits" aria-hidden="true">
          <span className="orbit orbit-1" />
          <span className="orbit orbit-2" />
          <span className="orbit orbit-3" />
        </div>

        <Brand className="login-brand" />

        <div className="login-hero">
          <div className="login-eyebrow">
            <i />
            智能合同审查平台
          </div>
          <h1>
            让每一份合同，
            <br />
            经得起推敲。
          </h1>
          <p className="login-lead">
            面向企业法务与律所团队的 AI 合同审查工作台，从条款识别、风险分级到修改建议与报告生成，全程留痕、可追溯。
          </p>
        </div>

        <div className="login-flow" aria-label="审查流程">
          {[
            { icon: Upload, label: '上传合同' },
            { icon: ShieldCheck, label: '风险识别' },
            { icon: Sparkles, label: '修改建议' },
            { icon: FileText, label: '生成报告' },
          ].map((item, index) => (
            <div className="login-flow-item-wrap" key={item.label}>
              <div className="login-flow-item">
                <span className="login-flow-icon">
                  <item.icon size={15} strokeWidth={2} />
                </span>
                <span>{item.label}</span>
              </div>
              {index < 3 && <ChevronRight size={15} className="login-flow-arrow" />}
            </div>
          ))}
        </div>

        <div className="login-showcase" aria-hidden="true">
          <div className="showcase-badge">
            <ShieldCheck size={15} />
            已识别 5 条风险
          </div>

          <div className="showcase-contract">
            <div className="showcase-contract-head">
              <span className="showcase-doc-icon">
                <FileText size={17} />
              </span>
              <strong>技术开发与知识产权合同（CCL-DRR-01）.txt</strong>
              <span className="showcase-percent">88%</span>
            </div>
            <div className="showcase-progress">
              <span />
            </div>
            <div className="showcase-caption">合同正文 · 第 2 条 知识产权归属与许可</div>
            <div className="skeleton-line w-100" />
            <div className="skeleton-line w-80" />
            <div className="skeleton-line w-70" />
            <div className="showcase-risk">
              <div className="showcase-risk-title">
                <span className="risk-pill high">
                  <i />
                  高风险
                </span>
                <strong>第 2 条 · 知识产权归属与许可</strong>
              </div>
              <p>双方确认，乙方保留技术的所有知识产权，但甲方享有非独占、不可转让的使用权。</p>
            </div>
            <div className="skeleton-line w-90" />
            <div className="skeleton-line w-70" />
          </div>

          <div className="showcase-suggestion">
            <div className="showcase-suggestion-title">
              <Sparkles size={17} />
              <strong>AI 修改建议</strong>
              <span>02</span>
            </div>
            <p>建议补充：甲方享有定制开发成果的完整知识产权，乙方核心算法仅授予永久使用许可。</p>
            <div className="showcase-suggestion-foot">
              <span>确定性引擎 · 10 条规则</span>
              <span className="showcase-adopt">采纳建议 <ArrowRight size={13} /></span>
            </div>
          </div>
        </div>

        <footer className="login-copyright">© 2026 衡契智能科技有限公司 · 法律科技服务</footer>
      </section>

      <section className="login-right">
        <div className="login-top-link">
          <span>首次使用？</span>
          <button type="button" onClick={() => setAuxModal('demo')}>预约产品演示</button>
        </div>

        <div className="login-mobile-brand">
          <Brand />
        </div>

        <div className="login-card">
          <h2>欢迎回来</h2>
          <p className="login-card-sub">登录衡契，继续高效审查每一份合同</p>

          <div className="login-tabs" role="tablist" aria-label="登录方式">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'password'}
              className={tab === 'password' ? 'is-active' : ''}
              onClick={() => { setTab('password'); setError('') }}
            >
              密码登录
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'code'}
              className={tab === 'code' ? 'is-active' : ''}
              onClick={() => { setTab('code'); setError('') }}
            >
              验证码登录
            </button>
          </div>

          <form className="login-form" onSubmit={handleSubmit} noValidate>
            <label className="login-field">
              <span className="login-label">邮箱 / 手机号</span>
              <div className={`login-input ${error && !account.trim() ? 'has-error' : ''}`}>
                <Mail size={17} />
                <input
                  type="text"
                  value={account}
                  onChange={(event) => setAccount(event.target.value)}
                  placeholder="name@company.com"
                  autoComplete="username"
                  aria-label="邮箱或手机号"
                />
              </div>
            </label>

            {tab === 'password' ? (
              <label className="login-field">
                <span className="login-label">登录密码</span>
                <div className="login-input">
                  <LockKeyhole size={17} />
                  <input
                    type={showPassword ? 'text' : 'password'}
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    placeholder="请输入登录密码"
                    autoComplete="current-password"
                    aria-label="登录密码"
                  />
                  <button
                    type="button"
                    className="login-input-action"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? '隐藏密码' : '显示密码'}
                  >
                    {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                  </button>
                </div>
              </label>
            ) : (
              <label className="login-field">
                <span className="login-label">验证码</span>
                <div className="login-input">
                  <ShieldCheck size={17} />
                  <input
                    type="text"
                    value={code}
                    onChange={(event) => setCode(event.target.value.replace(/\D/g, '').slice(0, 6))}
                    placeholder="请输入 6 位验证码"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    aria-label="验证码"
                  />
                  <button
                    type="button"
                    className="login-code-btn"
                    onClick={handleSendCode}
                    disabled={sendingCode || countdown > 0}
                  >
                    {sendingCode ? <Spinner size={14} /> : countdown > 0 ? `${countdown}s 后重发` : '获取验证码'}
                  </button>
                </div>
              </label>
            )}

            {tab === 'password' ? (
              <div className="login-options">
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={remember}
                    onChange={(event) => setRemember(event.target.checked)}
                  />
                  <span className="checkbox-box"><CheckCircle2 size={12} /></span>
                  记住我
                </label>
                <button type="button" className="login-text-link" onClick={() => setAuxModal('forgot')}>
                  忘记密码？
                </button>
              </div>
            ) : (
              <div className="login-options">
                <span className="login-demo-hint">演示环境验证码将自动填入：888888</span>
              </div>
            )}

            {error && <div className="login-error" role="alert">{error}</div>}

            <button type="submit" className="login-submit" disabled={loading}>
              {loading ? <Spinner size={18} /> : <ArrowRight size={18} />}
              {loading ? '正在登录…' : '登录工作台'}
            </button>

            <div className="login-divider">
              <span>或</span>
            </div>

            <button type="button" className="login-sso" onClick={() => setAuxModal('sso')}>
              <Building2 size={17} />
              使用企业 SSO 登录
            </button>

            <div className="login-trial">
              还没有账号？{' '}
              <button type="button" onClick={() => setAuxModal('demo')}>申请企业试用</button>
            </div>

            <div className="login-secure">
              <ShieldCheck size={14} />
              全程加密传输 · 已通过等保三级认证
            </div>
          </form>
        </div>

        <button type="button" className="login-demo-fill" onClick={fillDemo}>
          使用演示账号一键填充
        </button>
      </section>

      {auxModal === 'demo' && <DemoModal onClose={() => setAuxModal(null)} />}
      {auxModal === 'forgot' && <ForgotModal account={account} onClose={() => setAuxModal(null)} />}
      {auxModal === 'sso' && <SsoModal onClose={() => setAuxModal(null)} />}
    </div>
  )
}

function DemoModal({ onClose }: { onClose: () => void }) {
  const { pushToast } = useToast()
  const [name, setName] = useState('')
  const [company, setCompany] = useState('')
  const [contact, setContact] = useState('')
  const [note, setNote] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState('')

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!name.trim() || !contact.trim()) {
      setError('请填写联系人姓名以及手机号或邮箱。')
      return
    }
    setError('')
    setSubmitting(true)
    try {
      const isEmail = contact.includes('@')
      const res = await api.demoRequest({
        name: name.trim(),
        company: company.trim(),
        email: isEmail ? contact.trim() : '',
        phone: isEmail ? '' : contact.trim(),
        note: note.trim(),
      })
      setDone(res.message)
      pushToast('预约信息已提交。', 'success')
    } catch (err) {
      setError(formatError(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal onClose={onClose} maxWidth={500} labelledBy="demo-modal-title">
      {done ? (
        <div className="aux-modal-success">
          <span className="aux-modal-icon"><CheckCircle2 size={26} /></span>
          <h2 id="demo-modal-title">预约成功</h2>
          <p>{done}</p>
          <button type="button" className="btn btn-primary" onClick={onClose}>好的</button>
        </div>
      ) : (
        <form className="aux-modal" onSubmit={submit}>
          <div className="modal-eyebrow"><Sparkles size={14} /> 产品演示</div>
          <h2 id="demo-modal-title" className="modal-title">预约产品演示</h2>
          <p className="modal-subtitle">留下联系方式，我们的法律科技顾问将为您安排 30 分钟一对一演示。</p>
          <div className="form-grid two">
            <label className="field">
              <span>联系人姓名 *</span>
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="如：陈律师" maxLength={30} />
            </label>
            <label className="field">
              <span>公司 / 律所名称</span>
              <input value={company} onChange={(e) => setCompany(e.target.value)} placeholder="如：星河科技" maxLength={60} />
            </label>
          </div>
          <label className="field">
            <span>手机号或邮箱 *</span>
            <input value={contact} onChange={(e) => setContact(e.target.value)} placeholder="手机号或工作邮箱" maxLength={80} />
          </label>
          <label className="field">
            <span>希望了解的内容（可选）</span>
            <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} placeholder="如：合同审查证据链、团队协作、私有化部署…" maxLength={300} />
          </label>
          {error && <div className="form-alert error"><span>{error}</span></div>}
          <div className="modal-actions">
            <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? <Spinner size={16} /> : <ArrowRight size={16} />} 提交预约
            </button>
          </div>
        </form>
      )}
    </Modal>
  )
}

function ForgotModal({ account, onClose }: { account: string; onClose: () => void }) {
  const [value, setValue] = useState(account)
  const [message, setMessage] = useState('')
  const [loading, setLoading] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setLoading(true)
    try {
      const res = await api.forgot(value.trim())
      setMessage(res.message)
    } catch (err) {
      setMessage(formatError(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <Modal onClose={onClose} maxWidth={450} labelledBy="forgot-modal-title">
      <form className="aux-modal" onSubmit={submit}>
        <div className="modal-eyebrow"><LockKeyhole size={14} /> 账号安全</div>
        <h2 id="forgot-modal-title" className="modal-title">找回登录密码</h2>
        <p className="modal-subtitle">输入注册邮箱或手机号，我们将向您发送密码重置链接。</p>
        <label className="field">
          <span>邮箱 / 手机号</span>
          <input value={value} onChange={(e) => setValue(e.target.value)} placeholder="name@company.com" />
        </label>
        {message && (
          <div className="form-alert info" role="status">
            <CheckCircle2 size={16} />
            <span>{message}</span>
          </div>
        )}
        <div className="modal-actions">
          <button type="button" className="btn btn-ghost" onClick={onClose}>关闭</button>
          <button type="submit" className="btn btn-primary" disabled={loading}>
            {loading ? <Spinner size={16} /> : <Mail size={16} />} 发送重置链接
          </button>
        </div>
      </form>
    </Modal>
  )
}

function SsoModal({ onClose }: { onClose: () => void }) {
  const { pushToast } = useToast()
  const [domain, setDomain] = useState('')
  return (
    <Modal onClose={onClose} maxWidth={450} labelledBy="sso-modal-title">
      <form
        className="aux-modal"
        onSubmit={(event) => {
          event.preventDefault()
          if (!domain.trim()) return
          pushToast(`已向 ${domain.trim()} 的企业身份提供商发起 SSO 请求（演示环境请使用账号密码登录）。`, 'info')
          onClose()
        }}
      >
        <div className="modal-eyebrow"><Building2 size={14} /> 企业单点登录</div>
        <h2 id="sso-modal-title" className="modal-title">使用企业 SSO 登录</h2>
        <p className="modal-subtitle">输入企业邮箱域名，系统将跳转至贵司身份提供商完成认证。</p>
        <label className="field">
          <span>企业域名</span>
          <input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="例如：xinghe-tech.cn" />
        </label>
        <div className="modal-actions">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button type="submit" className="btn btn-primary"><ArrowRight size={16} /> 继续 SSO 登录</button>
        </div>
      </form>
    </Modal>
  )
}
