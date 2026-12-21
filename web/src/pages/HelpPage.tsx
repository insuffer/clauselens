import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  CircleHelp,
  Clock3,
  FileCheck2,
  FileText,
  Keyboard,
  LifeBuoy,
  MessageSquareText,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
} from 'lucide-react'
import { PageHeader } from '../components/ui'
import { useReviewModal } from '../context/ReviewModalContext'

const STEPS = [
  { icon: Upload, title: '上传合同', text: '支持文本型 PDF、DOCX、TXT、Markdown 或直接粘贴合同正文；扫描件与加密文件会被明确拒绝。' },
  { icon: ShieldCheck, title: '证据核验', text: '每条规则独立执行，支持性引文必须通过服务端证据句柄核验；缺失型结论必须提交负向证据。' },
  { icon: Sparkles, title: '风险分级与建议', text: '按 Playbook 风险等级输出高 / 中 / 低风险，并生成可直接采纳的条款修改建议。' },
  { icon: FileText, title: '生成与导出报告', text: '报告确定性渲染，保留条款原文定位与证据句柄，支持 PDF、Word、HTML 离线导出。' },
]

const FAQS = [
  {
    q: '衡契的 AI 审查与直接把合同发给大模型有什么不同？',
    a: '衡契不会让模型读一遍合同自由发挥。系统把审查拆成一组原子规则，每条规则独立执行并必须有且只有一个终态结论；模型提出的每条支持性引文都必须经服务端核验并签发证据句柄，最终写入报告的内容只能引用已签发的句柄。结论数量始终等于规则数量，不会静默跳过规则。',
  },
  {
    q: '为什么扫描件 PDF 会被拒绝？',
    a: '本版本明确关闭 OCR，只处理文本型合同。若 PDF 页面文本密度低于阈值，系统会将其判定为疑似扫描页并拒绝审查，同时列出具体页码；这避免了把“没解析出来”误判成“合同没有约定”，从而产生错误的缺失型结论。',
  },
  {
    q: '“未发现相关条款”的结论可靠吗？',
    a: '系统不会承诺“全文绝对不存在”。对于缺失型结论与禁止性规则的“未发现反例”，引擎会按查询族执行确定性检索，并按覆盖策略决定是否全量扫描所有可索引条款；审查报告会保存检索词、查询族和每个候选条款的排除理由作为负向证据。如果覆盖不足，结论会降级为需要人工复核，而不是伪装成缺失。',
  },
  {
    q: '“采纳建议”后会发生什么？',
    a: '采纳建议会更新该条款的复核状态，并在报告与风险条款列表中标记已采纳；修改建议不会自动改动合同原文。当前报告支持 PDF、Word 和 HTML 导出，保留原始条款定位与审阅留痕。',
  },
  {
    q: '当前版本覆盖哪些规则？',
    a: '默认审查清单为「采购与技术服务合同审查清单（供应商版）」，包含 10 条原子规则，覆盖付款期限、全额预付、迟延付款利息、单方解除、违约金上限、保密期限、知识产权归属、验收标准、争议解决与适用法律。你可以在风险规则库中查看每条规则的检查内容、覆盖策略与最近命中情况。',
  },
  {
    q: '合同数据会被发送到第三方吗？',
    a: '演示环境使用本地确定性审查引擎，默认不调用远程模型、不向远程追踪服务发送合同文本。若将来启用远程模型或远程 OTLP / Logfire 追踪，会在启动日志与部署文档中明确告知，并由管理员显式开启。',
  },
]

const SHORTCUTS = [
  { keys: ['Ctrl', 'K'], label: '打开全局搜索' },
  { keys: ['Esc'], label: '关闭弹窗或搜索面板' },
  { keys: ['Enter'], label: '打开搜索结果中的第一项' },
]

export default function HelpPage() {
  const navigate = useNavigate()
  const { openReviewModal } = useReviewModal()
  const [query, setQuery] = useState('')
  const [openIndex, setOpenIndex] = useState<number | null>(0)

  const filteredFaqs = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return FAQS
    return FAQS.filter((item) => item.q.toLowerCase().includes(q) || item.a.toLowerCase().includes(q))
  }, [query])

  return (
    <div className="page help-page">
      <PageHeader
        title="帮助中心"
        subtitle="了解衡契的审查流程、证据契约与常见问题；如需进一步支持，可通过产品演示预约联系我们。"
      />

      <section className="help-hero">
        <div className="help-hero-copy">
          <span className="help-hero-eyebrow"><BookOpen size={14} /> 衡契使用指南</span>
          <h2>让每一份合同，经得起推敲。</h2>
          <p>从上传合同到导出可追溯报告，只需四步。所有结论都保留条款定位与证据句柄，方便法务人员复核。</p>
          <div className="help-hero-actions">
            <button type="button" className="btn btn-primary" onClick={() => openReviewModal('file')}>
              <Upload size={16} /> 上传合同开始审查
            </button>
            <button type="button" className="btn btn-outline-light" onClick={() => navigate('/rules')}>
              <ShieldCheck size={16} /> 查看风险规则库
            </button>
          </div>
        </div>
        <div className="help-hero-search">
          <label htmlFor="help-search">在帮助中心搜索</label>
          <div className="help-search-box">
            <Search size={17} />
            <input
              id="help-search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索问题，例如：扫描件、证据句柄、采纳建议…"
            />
            {query && <button type="button" onClick={() => setQuery('')}>清除</button>}
          </div>
          <div className="help-search-tags">
            {['扫描件', '证据句柄', '负向证据', '采纳建议'].map((tag) => (
              <button key={tag} type="button" onClick={() => setQuery(tag)}>{tag}</button>
            ))}
          </div>
        </div>
      </section>

      <section className="help-steps">
        {STEPS.map((step, index) => (
          <article className="card help-step-card" key={step.title}>
            <div className="help-step-top">
              <span className="help-step-icon"><step.icon size={19} /></span>
              <span className="help-step-no">0{index + 1}</span>
            </div>
            <h3>{step.title}</h3>
            <p>{step.text}</p>
          </article>
        ))}
      </section>

      <div className="help-grid">
        <section className="card help-faq-card">
          <div className="help-section-head">
            <div>
              <h2>常见问题</h2>
              <p>共 {filteredFaqs.length} 个相关问题</p>
            </div>
            <CircleHelp size={20} />
          </div>
          {filteredFaqs.length === 0 ? (
            <div className="help-empty">
              <Search size={22} />
              <strong>没有找到相关问题</strong>
              <span>尝试更换关键词，或联系我们的产品顾问获取帮助。</span>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setQuery('')}>清除搜索</button>
            </div>
          ) : (
            <div className="faq-list">
              {filteredFaqs.map((item) => {
                const realIndex = FAQS.findIndex((f) => f.q === item.q)
                const open = openIndex === realIndex
                return (
                  <div className={`faq-item ${open ? 'is-open' : ''}`} key={item.q}>
                    <button type="button" className="faq-question" onClick={() => setOpenIndex(open ? null : realIndex)} aria-expanded={open}>
                      <span>{item.q}</span>
                      <ChevronDown size={17} />
                    </button>
                    {open && <p className="faq-answer">{item.a}</p>}
                  </div>
                )
              })}
            </div>
          )}
        </section>

        <div className="help-side">
          <section className="card help-card">
            <div className="help-card-head">
              <span className="help-card-icon tone-cyan"><FileCheck2 size={18} /></span>
              <h3>演示环境信息</h3>
            </div>
            <div className="help-kv-list">
              <div><span>演示账号</span><code>lin.zhiyuan@xinghe-tech.cn</code></div>
              <div><span>登录密码</span><code>hengqi2025</code></div>
              <div><span>验证码</span><code>888888</code></div>
              <div><span>当前版本</span><b>ClauseLens Runtime v0.4.1</b></div>
              <div><span>条款库版本</span><b>标准条款库 v2.4</b></div>
            </div>
            <p className="help-card-note">登录页已预填演示账号与密码，点击「登录工作台」即可进入；也可以点击「验证码登录」体验验证码流程。</p>
          </section>

          <section className="card help-card">
            <div className="help-card-head">
              <span className="help-card-icon tone-amber"><Keyboard size={18} /></span>
              <h3>快捷操作</h3>
            </div>
            <div className="shortcut-list">
              {SHORTCUTS.map((item) => (
                <div key={item.label}>
                  <span>{item.label}</span>
                  <span className="shortcut-keys">
                    {item.keys.map((key) => <kbd key={key}>{key}</kbd>)}
                  </span>
                </div>
              ))}
            </div>
          </section>

          <section className="help-contact-card">
            <span className="help-contact-icon"><LifeBuoy size={20} /></span>
            <h3>需要更多帮助？</h3>
            <p>产品顾问将在 1 个工作日内回复，可协助评估团队版 / 私有化部署方案。</p>
            <button type="button" className="btn btn-primary" onClick={() => navigate('/login')}>
              <MessageSquareText size={15} /> 返回登录页预约演示
            </button>
          </section>
        </div>
      </div>

      <section className="help-disclaimer">
        <AlertTriangle size={18} />
        <div>
          <strong>重要提示</strong>
          <p>衡契提供的审查结论与修改建议仅用于辅助企业法务与业务人员审阅合同，不构成正式法律意见，也不能替代执业律师的专业判断。对于高风险条款或涉及重大权益的安排，请在签署前由具备资质的法律专业人员复核确认。</p>
        </div>
        <div className="help-disclaimer-tags">
          <span><CheckCircle2 size={13} /> 证据句柄可回链</span>
          <span><Clock3 size={13} /> 全流程留痕</span>
          <span><ShieldCheck size={13} /> 默认本地处理</span>
        </div>
      </section>
    </div>
  )
}
