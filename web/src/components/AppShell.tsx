import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import {
  ArrowRight,
  BarChart3,
  Bell,
  Building2,
  CheckCheck,
  ChevronDown,
  CircleHelp,
  ClipboardCheck,
  FileText,
  FolderKanban,
  HelpCircle,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Menu,
  Search,
  Settings,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react'
import Brand from './Brand'
import { RiskPill } from './ui'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api } from '../lib/api'
import type { NotificationItem, SearchResults, TaskStatus } from '../types'

const WORKSPACE_NAV = [
  { to: '/', label: '工作台', icon: LayoutDashboard, end: true },
  { to: '/contracts', label: '合同审查', icon: FileText },
  { to: '/tasks', label: '审查任务', icon: ListChecks },
  { to: '/manual-reviews', label: '待人工复核', icon: ClipboardCheck },
  { to: '/templates', label: '模板库', icon: FolderKanban },
  { to: '/rules', label: '风险规则库', icon: ShieldCheck },
  { to: '/reports', label: '报告中心', icon: BarChart3 },
]

const OTHER_NAV = [
  { to: '/settings', label: '系统设置', icon: Settings },
  { to: '/help', label: '帮助中心', icon: HelpCircle },
]

const EMPTY_SEARCH: SearchResults = { contracts: [], tasks: [], risks: [], rules: [], templates: [] }

function Sidebar({
  mobileOpen,
  onClose,
  onLogout,
}: {
  mobileOpen: boolean
  onClose: () => void
  onLogout: () => void
}) {
  const { user } = useAuth()
  const { pushToast } = useToast()
  const [workspaceOpen, setWorkspaceOpen] = useState(false)
  const workspaceRef = useRef<HTMLDivElement>(null)
  const location = useLocation()

  useEffect(() => {
    onClose()
    setWorkspaceOpen(false)
  }, [location.pathname, onClose])

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (workspaceRef.current && !workspaceRef.current.contains(event.target as Node)) {
        setWorkspaceOpen(false)
      }
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  const quota = user?.workspace ?? {
    id: 'ws_xinghe',
    name: '星河科技',
    plan: '法务部 · 企业版',
    quotaUsed: 7,
    quotaTotal: 200,
  }
  const quotaPercent = Math.min(100, Math.round((quota.quotaUsed / Math.max(1, quota.quotaTotal)) * 100))

  return (
    <aside className={`sidebar ${mobileOpen ? 'is-open' : ''}`} aria-label="主导航">
      <div className="sidebar-top">
        <Brand />
        <button type="button" className="sidebar-mobile-close" onClick={onClose} aria-label="关闭导航">
          <X size={18} />
        </button>
      </div>

      <div className="workspace-wrap" ref={workspaceRef}>
        <button
          type="button"
          className="workspace-switch"
          onClick={() => setWorkspaceOpen((v) => !v)}
          aria-expanded={workspaceOpen}
        >
          <span className="workspace-icon">
            <Building2 size={16} />
          </span>
          <span className="workspace-text">
            <strong>{quota.name}</strong>
            <small>{quota.plan}</small>
          </span>
          <ChevronDown size={16} className={`workspace-chevron ${workspaceOpen ? 'is-open' : ''}`} />
        </button>
        {workspaceOpen && (
          <div className="workspace-menu">
            <button type="button" className="workspace-option is-active" onClick={() => setWorkspaceOpen(false)}>
              <span className="workspace-option-dot" />
              <span>
                <strong>星河科技 · 法务部</strong>
                <small>企业版 · 当前工作空间</small>
              </span>
            </button>
            <button
              type="button"
              className="workspace-option"
              onClick={() => {
                setWorkspaceOpen(false)
                pushToast('演示环境当前仅开放「星河科技 · 法务部」工作空间。', 'info')
              }}
            >
              <span className="workspace-option-dot muted" />
              <span>
                <strong>星河科技 · 知识产权组</strong>
                <small>团队版 · 演示中不可切换</small>
              </span>
            </button>
          </div>
        )}
      </div>

      <div className="sidebar-scroll">
        <div className="nav-section-label">工作空间</div>
        <nav className="nav-list">
          {WORKSPACE_NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `nav-item ${isActive ? 'is-active' : ''}`}
            >
              <item.icon size={17} strokeWidth={1.9} />
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="nav-divider" />
        <div className="nav-section-label">其他</div>
        <nav className="nav-list">
          {OTHER_NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) => `nav-item ${isActive ? 'is-active' : ''}`}
            >
              <item.icon size={17} strokeWidth={1.9} />
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>
      </div>

      <div className="sidebar-bottom">
        <div className="quota-card">
          <div className="quota-title">
            <Sparkles size={14} />
            <span>本月审查额度</span>
          </div>
          <div className="quota-numbers">
            <strong>{quota.quotaUsed}</strong>
            <span>/ {quota.quotaTotal} 份</span>
          </div>
          <div className="quota-track" role="progressbar" aria-valuenow={quota.quotaUsed} aria-valuemin={0} aria-valuemax={quota.quotaTotal}>
            <span style={{ width: `${quotaPercent}%` }} />
          </div>
          <button
            type="button"
            className="quota-link"
            onClick={() => pushToast('演示环境已解锁全部企业版功能，无需升级。', 'info')}
          >
            升级专业版 <ArrowRight size={13} />
          </button>
        </div>

        <div className="sidebar-user">
          <span className="avatar">{user?.avatarInitial || '林'}</span>
          <span className="sidebar-user-text">
            <strong>{user?.name || '林知远'}</strong>
            <small>{user?.role || '法务经理'}</small>
          </span>
          <button type="button" className="icon-button ghost" onClick={onLogout} title="退出登录" aria-label="退出登录">
            <LogOut size={16} />
          </button>
        </div>
      </div>
    </aside>
  )
}

function NotificationsPanel({
  items,
  onReadAll,
  onOpen,
}: {
  items: NotificationItem[]
  onReadAll: () => void
  onOpen: (item: NotificationItem) => void
}) {
  return (
    <div className="notif-panel" role="menu">
      <div className="notif-head">
        <strong>消息通知</strong>
        <button type="button" onClick={onReadAll}>
          <CheckCheck size={14} /> 全部已读
        </button>
      </div>
      <div className="notif-list">
        {items.length === 0 && <div className="notif-empty">暂无新通知</div>}
        {items.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`notif-item ${item.read ? '' : 'is-unread'}`}
            onClick={() => onOpen(item)}
          >
            <span className={`notif-dot tone-${item.tone}`} />
            <span className="notif-copy">
              <strong>{item.title}</strong>
              <span>{item.body}</span>
              <small>{item.createdLabel}</small>
            </span>
            {!item.read && <i className="notif-unread-dot" />}
          </button>
        ))}
      </div>
    </div>
  )
}

function SearchOverlay({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<SearchResults>(EMPTY_SEARCH)
  const [loading, setLoading] = useState(false)
  const [searched, setSearched] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    inputRef.current?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = prev
    }
  }, [onClose])

  useEffect(() => {
    const q = query.trim()
    if (!q) {
      setResults(EMPTY_SEARCH)
      setSearched(false)
      setLoading(false)
      return
    }
    setLoading(true)
    const timer = window.setTimeout(() => {
      api
        .search(q)
        .then((res) => {
          setResults(res)
          setSearched(true)
        })
        .catch(() => {
          setResults(EMPTY_SEARCH)
          setSearched(true)
        })
        .finally(() => setLoading(false))
    }, 220)
    return () => window.clearTimeout(timer)
  }, [query])

  const go = (path: string) => {
    onClose()
    navigate(path)
  }

  const total =
    results.contracts.length + results.tasks.length + results.risks.length + results.rules.length + results.templates.length

  const quickLinks = [
    { label: '审查工作台', path: '/', icon: LayoutDashboard },
    { label: '合同审查', path: '/contracts', icon: FileText },
    { label: '审查任务', path: '/tasks', icon: ListChecks },
    { label: '风险规则库', path: '/rules', icon: ShieldCheck },
    { label: '报告中心', path: '/reports', icon: BarChart3 },
  ]

  return createPortal(
    <div
      className="command-overlay"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div className="command-panel" role="dialog" aria-modal="true" aria-label="全局搜索">
        <div className="command-input-wrap">
          <Search size={18} />
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索合同、条款、审查任务或规则…"
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                if (results.contracts[0]) go(`/tasks/${results.contracts[0].id}`)
                else if (results.tasks[0]) go(`/tasks/${results.tasks[0].contractId}`)
                else if (query.trim()) go(`/contracts?q=${encodeURIComponent(query.trim())}`)
              }
            }}
          />
          <kbd>ESC</kbd>
        </div>

        <div className="command-body">
          {!query.trim() && (
            <>
              <div className="command-section-title">快速前往</div>
              <div className="command-quick">
                {quickLinks.map((link) => (
                  <button key={link.path} type="button" onClick={() => go(link.path)}>
                    <link.icon size={15} />
                    {link.label}
                  </button>
                ))}
              </div>
              <div className="command-hint">
                <span>试试搜索</span>
                <button type="button" onClick={() => setQuery('知识产权')}>知识产权</button>
                <button type="button" onClick={() => setQuery('付款')}>付款期限</button>
                <button type="button" onClick={() => setQuery('保密')}>保密义务</button>
              </div>
            </>
          )}

          {query.trim() && loading && <div className="command-loading">正在检索合同、条款与规则…</div>}

          {query.trim() && !loading && searched && total === 0 && (
            <div className="command-empty">
              <Search size={22} />
              <strong>未找到与「{query.trim()}」相关的内容</strong>
              <span>可以尝试更短的关键词，或直接浏览合同审查列表。</span>
            </div>
          )}

          {query.trim() && !loading && total > 0 && (
            <div className="command-results">
              {results.contracts.length > 0 && (
                <div className="command-group">
                  <div className="command-section-title">合同</div>
                  {results.contracts.map((item) => (
                    <button key={item.id} type="button" className="command-result" onClick={() => go(`/tasks/${item.id}`)}>
                      <span className="command-result-icon"><FileText size={15} /></span>
                      <span className="command-result-text">
                        <strong>{item.title}</strong>
                        <small>{item.code}</small>
                      </span>
                      <RiskPill level={item.riskLevel} />
                    </button>
                  ))}
                </div>
              )}

              {results.risks.length > 0 && (
                <div className="command-group">
                  <div className="command-section-title">风险条款</div>
                  {results.risks.map((item) => (
                    <button key={item.id} type="button" className="command-result" onClick={() => go(`/tasks/${item.contractId}`)}>
                      <span className="command-result-icon"><ShieldCheck size={15} /></span>
                      <span className="command-result-text">
                        <strong>{item.clauseLabel} · {item.title}</strong>
                        <small>{item.contractTitle} — {item.description}</small>
                      </span>
                      <RiskPill level={item.riskLevel} />
                    </button>
                  ))}
                </div>
              )}

              {results.tasks.length > 0 && (
                <div className="command-group">
                  <div className="command-section-title">审查任务</div>
                  {results.tasks.map((item) => (
                    <button key={item.id} type="button" className="command-result" onClick={() => go(`/tasks/${item.contractId}`)}>
                      <span className="command-result-icon"><ListChecks size={15} /></span>
                      <span className="command-result-text">
                        <strong>{item.name}</strong>
                        <small>{item.code} · {statusLabel(item.status)}</small>
                      </span>
                    </button>
                  ))}
                </div>
              )}

              {results.rules.length > 0 && (
                <div className="command-group">
                  <div className="command-section-title">审查规则</div>
                  {results.rules.map((item) => (
                    <button key={item.id} type="button" className="command-result" onClick={() => go('/rules')}>
                      <span className="command-result-icon"><ShieldCheck size={15} /></span>
                      <span className="command-result-text">
                        <strong>{item.title}</strong>
                        <small>{item.id}</small>
                      </span>
                      <RiskPill level={item.risk} />
                    </button>
                  ))}
                </div>
              )}

              {results.templates.length > 0 && (
                <div className="command-group">
                  <div className="command-section-title">合同模板</div>
                  {results.templates.map((item) => (
                    <button key={item.id} type="button" className="command-result" onClick={() => go('/templates')}>
                      <span className="command-result-icon"><FolderKanban size={15} /></span>
                      <span className="command-result-text">
                        <strong>{item.name}</strong>
                        <small>{item.category} · {item.description}</small>
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        <div className="command-footer">
          <span><kbd>Enter</kbd> 打开首个结果</span>
          <button type="button" onClick={() => { if (query.trim()) go(`/contracts?q=${encodeURIComponent(query.trim())}`) }}>
            在合同审查中查看全部 <ArrowRight size={13} />
          </button>
        </div>
      </div>
    </div>,
    document.body,
  )
}

function statusLabel(status: TaskStatus): string {
  return status === 'completed' ? '已完成' : status === 'reviewing' ? '审查中' : '待审查'
}

export default function AppShell() {
  const { user, logout } = useAuth()
  const { pushToast } = useToast()
  const navigate = useNavigate()
  const location = useLocation()
  const [mobileOpen, setMobileOpen] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [notifOpen, setNotifOpen] = useState(false)
  const [notifications, setNotifications] = useState<NotificationItem[]>([])
  const notifRef = useRef<HTMLDivElement>(null)

  const loadNotifications = useCallback(() => {
    api
      .notifications()
      .then((res) => setNotifications(res.items))
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    loadNotifications()
  }, [loadNotifications])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setNotifOpen(false)
        setSearchOpen(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (notifRef.current && !notifRef.current.contains(event.target as Node)) setNotifOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  const unread = notifications.filter((n) => !n.read).length

  const handleLogout = async () => {
    await logout()
    pushToast('已安全退出登录。', 'info')
    navigate('/login', { replace: true })
  }

  const handleReadAll = async () => {
    try {
      const res = await api.readNotifications()
      setNotifications(res.items)
    } catch {
      pushToast('操作失败，请稍后重试。', 'error')
    }
  }

  const handleOpenNotification = async (item: NotificationItem) => {
    if (!item.read) {
      try {
        const res = await api.readNotifications([item.id])
        setNotifications(res.items)
      } catch {
        // ignore read failure
      }
    }
    setNotifOpen(false)
    if (item.link) navigate(item.link)
  }

  const closeMobile = useCallback(() => setMobileOpen(false), [])

  const pageTitle = useMemo(() => {
    const path = location.pathname
    const titles: [string, string][] = [
      ['/', '审查工作台'],
      ['/contracts', '合同审查'],
      ['/tasks/', '合同审查详情'],
      ['/tasks', '审查任务'],
      ['/templates', '模板库'],
      ['/rules', '风险规则库'],
      ['/reports', '报告中心'],
      ['/settings', '系统设置'],
      ['/help', '帮助中心'],
    ]
    const found = titles.find(([prefix]) => (prefix === '/' ? path === '/' : path === prefix || path.startsWith(prefix)))
    return found ? found[1] : '衡契 HENGQI AI'
  }, [location.pathname])

  useEffect(() => {
    document.title = `${pageTitle} · 衡契 HENGQI AI`
  }, [pageTitle])

  return (
    <div className="app-shell">
      <Sidebar mobileOpen={mobileOpen} onClose={closeMobile} onLogout={handleLogout} />
      {mobileOpen && <div className="sidebar-backdrop" onClick={closeMobile} aria-hidden="true" />}

      <div className="app-main">
        <header className="topbar">
          <div className="topbar-left">
            <button type="button" className="icon-button mobile-menu-btn" onClick={() => setMobileOpen(true)} aria-label="打开导航">
              <Menu size={20} />
            </button>
            <button type="button" className="topbar-search" onClick={() => setSearchOpen(true)}>
              <Search size={17} />
              <span>搜索合同、条款或审查任务</span>
              <kbd>⌘K</kbd>
            </button>
          </div>
          <div className="topbar-right">
            <span className="engine-pill" title="审查引擎运行正常">
              <i />
              AI 引擎在线
            </span>
            <div className="notif-wrap" ref={notifRef}>
              <button
                type="button"
                className={`icon-button topbar-icon ${notifOpen ? 'is-active' : ''}`}
                onClick={() => {
                  setNotifOpen((v) => !v)
                  if (!notifOpen) loadNotifications()
                }}
                aria-label="消息通知"
                aria-expanded={notifOpen}
              >
                <Bell size={17} />
                {unread > 0 && <i className="bell-dot" />}
              </button>
              {notifOpen && (
                <NotificationsPanel items={notifications} onReadAll={handleReadAll} onOpen={handleOpenNotification} />
              )}
            </div>
            <button
              type="button"
              className="icon-button topbar-icon"
              onClick={() => navigate('/help')}
              aria-label="帮助中心"
              title="帮助中心"
            >
              <CircleHelp size={17} />
            </button>
            {user && (
              <span className="topbar-user-mobile" aria-hidden="true">
                {user.avatarInitial}
              </span>
            )}
          </div>
        </header>

        <main className="page-container">
          <Outlet />
        </main>
      </div>

      {searchOpen && <SearchOverlay onClose={() => setSearchOpen(false)} />}
    </div>
  )
}
