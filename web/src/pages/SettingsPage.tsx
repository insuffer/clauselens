import { useEffect, useState, type ReactNode } from 'react'
import {
  AlertTriangle,
  Bell,
  Building2,
  Check,
  Clock3,
  Database,
  Mail,
  RefreshCw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Smartphone,
  UserRound,
} from 'lucide-react'
import { PageHeader, Spinner, Toggle } from '../components/ui'
import { api, formatError } from '../lib/api'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import type { SettingsData, SettingsResponse, User } from '../types'

const STANCE_OPTIONS: { value: SettingsData['reviewStance']; title: string; description: string }[] = [
  { value: 'conservative', title: '稳健优先', description: '对中高风险条款均给出详细修改建议，适合重大合同。' },
  { value: 'balanced', title: '均衡模式', description: '推荐。按 10 条规则与覆盖策略平衡检出率与人工工作量。' },
  { value: 'growth', title: '效率优先', description: '聚焦高风险条款，低风险条款合并为摘要提示。' },
]

export default function SettingsPage() {
  const { refreshUser } = useAuth()
  const { pushToast } = useToast()
  const [data, setData] = useState<SettingsResponse | null>(null)
  const [form, setForm] = useState<SettingsData | null>(null)
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  const load = async () => {
    setLoading(true)
    setError('')
    try {
      const res = await api.settings()
      setData(res)
      setForm(res.settings)
      setUser(res.user)
    } catch (err) {
      setError(formatError(err))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const update = <K extends keyof SettingsData>(key: K, value: SettingsData[K]) => {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev))
  }

  const save = async () => {
    if (!form || saving) return
    setSaving(true)
    try {
      const res = await api.updateSettings(form)
      setForm(res.settings)
      pushToast('设置已保存，新的审查偏好将在下一次审查中生效。', 'success')
      await refreshUser()
    } catch (err) {
      pushToast(formatError(err), 'error')
    } finally {
      setSaving(false)
    }
  }

  const reset = () => {
    if (!data) return
    setForm(data.defaults)
    pushToast('已恢复默认设置，请点击「保存设置」使其生效。', 'info')
  }

  if (loading && !form) {
    return (
      <div className="page settings-page">
        <div className="skeleton-line w-30 tall" />
        <div className="settings-grid">
          {[0, 1, 2, 3].map((i) => <div className="skeleton-block settings-skeleton" key={i} />)}
        </div>
      </div>
    )
  }

  if (error || !form) {
    return (
      <div className="page">
        <div className="error-panel">
          <AlertTriangle size={26} />
          <h2>设置加载失败</h2>
          <p>{error || '无法读取工作空间设置。'}</p>
          <button type="button" className="btn btn-primary" onClick={load}><RefreshCw size={15} /> 重新加载</button>
        </div>
      </div>
    )
  }

  const quotaUsed = user?.workspace.quotaUsed ?? 128
  const quotaTotal = user?.workspace.quotaTotal ?? 200
  const quotaPercent = Math.min(100, Math.round((quotaUsed / Math.max(1, quotaTotal)) * 100))

  return (
    <div className="page settings-page">
      <PageHeader
        title="系统设置"
        subtitle="管理企业工作空间、审查偏好、通知方式与数据合规策略。"
        actions={
          <>
            <button type="button" className="btn btn-ghost" onClick={reset}>
              <RefreshCw size={15} /> 恢复默认
            </button>
            <button type="button" className="btn btn-primary" onClick={save} disabled={saving}>
              {saving ? <Spinner size={15} /> : <Save size={15} />} 保存设置
            </button>
          </>
        }
      />

      <div className="settings-grid">
        <div className="settings-col">
        {/* Workspace & account */}
        <section className="card settings-card">
          <div className="settings-card-head">
            <span className="settings-icon tone-cyan"><Building2 size={18} /></span>
            <div>
              <h2>工作空间与账号</h2>
              <p>当前企业工作空间与登录账号信息</p>
            </div>
          </div>
          <div className="settings-account">
            <span className="avatar large">{user?.avatarInitial || '林'}</span>
            <div>
              <strong>{user?.name || '林知远'}</strong>
              <span>{user?.role || '法务经理'} · {user?.company || '星河科技有限公司'}</span>
            </div>
            <span className="plan-chip">{form.plan}</span>
          </div>
          <div className="settings-form-grid">
            <label className="field">
              <span>工作空间名称</span>
              <input value={form.workspaceName} onChange={(e) => update('workspaceName', e.target.value)} maxLength={40} />
            </label>
            <label className="field">
              <span>版本套餐</span>
              <input value={form.plan} readOnly className="readonly" />
            </label>
            <label className="field">
              <span><Mail size={12} /> 登录邮箱</span>
              <input value={user?.email || ''} readOnly className="readonly" />
            </label>
            <label className="field">
              <span><Smartphone size={12} /> 绑定手机</span>
              <input value={user?.phone ? user.phone.replace(/(\d{3})\d{4}(\d{4})/, '$1****$2') : ''} readOnly className="readonly" />
            </label>
          </div>
          <div className="settings-quota">
            <div className="settings-quota-head">
              <span>本月审查额度</span>
              <strong>{quotaUsed} / {quotaTotal} 份</strong>
            </div>
            <div className="quota-track large"><span style={{ width: `${quotaPercent}%` }} /></div>
            <p>每月 1 日重置额度。企业版支持按需增购审查份数与私有化部署。</p>
          </div>
        </section>

        {/* Notifications */}
        <section className="card settings-card">
          <div className="settings-card-head">
            <span className="settings-icon tone-amber"><Bell size={18} /></span>
            <div>
              <h2>通知设置</h2>
              <p>选择审查结果与风险提醒的送达方式</p>
            </div>
          </div>
          <div className="settings-toggle-list">
            <SettingToggle
              title="站内通知"
              description="高风险报告待确认、审查任务完成时在右上角消息中心提醒。"
              checked={form.notifyInApp}
              onChange={(v) => update('notifyInApp', v)}
            />
            <SettingToggle
              title="邮件通知"
              description="向登录邮箱发送审查完成摘要与高风险报告确认链接。"
              checked={form.notifyEmail}
              onChange={(v) => update('notifyEmail', v)}
            />
            <SettingToggle
              title="短信通知"
              description="仅推送高风险报告待确认提醒，可能产生短信费用。"
              checked={form.notifySms}
              onChange={(v) => update('notifySms', v)}
            />
            <SettingToggle
              title="高风险条款强制人工确认"
              description="包含高风险条款的报告在导出归档前需由法务人员确认。"
              checked={form.highRiskReview}
              onChange={(v) => update('highRiskReview', v)}
            />
          </div>
        </section>
        </div>

        <div className="settings-col">
        {/* Review preference */}
        <section className="card settings-card">
          <div className="settings-card-head">
            <span className="settings-icon tone-blue"><SlidersHorizontal size={18} /></span>
            <div>
              <h2>审查偏好</h2>
              <p>控制默认规则清单与报告的生成方式</p>
            </div>
          </div>
          <label className="field">
            <span>默认审查清单（Playbook）</span>
            <select value={form.defaultPlaybook} onChange={(e) => update('defaultPlaybook', e.target.value)}>
              <option value="vendor-purchase-cn">采购与技术服务合同审查清单（供应商版）</option>
            </select>
          </label>
          <div className="settings-block-label">审查立场</div>
          <div className="stance-options">
            {STANCE_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                className={`stance-option ${form.reviewStance === option.value ? 'is-active' : ''}`}
                onClick={() => update('reviewStance', option.value)}
              >
                <span className="stance-radio">{form.reviewStance === option.value && <Check size={12} />}</span>
                <span>
                  <strong>{option.title}</strong>
                  <small>{option.description}</small>
                </span>
              </button>
            ))}
          </div>
          <div className="settings-toggle-list">
            <SettingToggle
              title="审查完成后自动生成报告"
              description="审查结束即生成可导出的 PDF / Word / HTML 报告，保留条款定位与证据句柄。"
              checked={form.autoGenerateReport}
              onChange={(v) => update('autoGenerateReport', v)}
            />
            <SettingToggle
              title="低风险条款合并为摘要"
              description="低风险提示不逐条打断阅读，在报告摘要中统一呈现。"
              checked={form.lowRiskDigest}
              onChange={(v) => update('lowRiskDigest', v)}
            />
          </div>
        </section>

        {/* Data & compliance */}
        <section className="card settings-card">
          <div className="settings-card-head">
            <span className="settings-icon tone-green"><ShieldCheck size={18} /></span>
            <div>
              <h2>数据与合规</h2>
              <p>证据契约、数据保留与界面语言设置</p>
            </div>
          </div>
          <div className="settings-form-grid">
            <label className="field">
              <span><Clock3 size={12} /> 审查记录保留期限</span>
              <select value={String(form.dataRetentionDays)} onChange={(e) => update('dataRetentionDays', Number(e.target.value))}>
                <option value="30">30 天</option>
                <option value="90">90 天</option>
                <option value="180">180 天（推荐）</option>
                <option value="365">365 天</option>
              </select>
            </label>
            <label className="field">
              <span>界面语言</span>
              <select value={form.language} onChange={(e) => update('language', e.target.value)}>
                <option value="zh-CN">简体中文</option>
                <option value="en-US" disabled>English（即将支持）</option>
              </select>
            </label>
          </div>
          <div className="settings-toggle-list">
            <SettingToggle
              title="强制证据句柄核验"
              description="所有结论必须绑定服务端签发的证据句柄；缺失型结论必须提交负向证据覆盖候选集。"
              checked={form.strictEvidence}
              onChange={(v) => update('strictEvidence', v)}
              icon={<Database size={14} />}
            />
          </div>
          <div className="compliance-box">
            <div className="compliance-row"><ShieldCheck size={15} /><span>传输加密</span><b>已开启 · TLS 1.3</b></div>
            <div className="compliance-row"><ShieldCheck size={15} /><span>审查引擎</span><b>本地确定性引擎（默认不向第三方远程追踪）</b></div>
            <div className="compliance-row"><ShieldCheck size={15} /><span>等保认证</span><b>等保三级（演示数据）</b></div>
          </div>
        </section>
        </div>
      </div>

      <div className="settings-footer">
        <div>
          <UserRound size={15} />
          <span>设置仅对当前工作空间生效，保存后立即写入运行工件配置。</span>
        </div>
        <button type="button" className="btn btn-primary" onClick={save} disabled={saving}>
          {saving ? <Spinner size={15} /> : <Save size={15} />} 保存设置
        </button>
      </div>
    </div>
  )
}

function SettingToggle({
  title,
  description,
  checked,
  onChange,
  icon,
}: {
  title: string
  description: string
  checked: boolean
  onChange: (value: boolean) => void
  icon?: ReactNode
}) {
  return (
    <div className="setting-toggle-row">
      <div>
        <strong>{icon}{title}</strong>
        <p>{description}</p>
      </div>
      <Toggle checked={checked} onChange={onChange} label={title} />
    </div>
  )
}
