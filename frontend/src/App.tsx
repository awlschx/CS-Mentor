import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import {
  Activity, Bell, BookOpen, ChevronDown, ChevronRight, CircleUserRound, ClipboardPenLine,
  Compass, LayoutGrid, LibraryBig, LogIn, LogOut, Menu, MessagesSquare, Mic, Moon,
  PanelLeft, Search, Sun, X,
} from 'lucide-react'
import { Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { subjects, useSession, useTrace } from './lib'
import { useWorkspace } from './workspace'
import Dashboard from './pages/Dashboard'
import FocusTimer from './FocusTimer'
import Inspector from './Inspector'

const Account = lazy(() => import('./pages/Account'))
const Interview = lazy(() => import('./pages/Interview'))
const Library = lazy(() => import('./pages/Library'))
const Planner = lazy(() => import('./pages/Planner'))
const Quiz = lazy(() => import('./pages/Quiz'))
const Tutor = lazy(() => import('./pages/Tutor'))

const navigation = [
  { to: '/', label: '学习总览', icon: LayoutGrid },
  { to: '/planner', label: '学习计划', icon: Compass },
  { to: '/tutor', label: 'AI 答疑', icon: MessagesSquare },
  { to: '/quiz', label: '自适应练习', icon: ClipboardPenLine },
  { to: '/interview', label: '模拟面试', icon: Mic },
  { to: '/library', label: '知识库', icon: LibraryBig },
  { to: '/account', label: '学习画像', icon: CircleUserRound },
]
type Overlay = 'search' | 'review' | 'user' | 'trace' | 'menu'
type Workspace = ReturnType<typeof useWorkspace>

function Brand() {
  return <Link className="brand" to="/" aria-label="CS-Mentor 首页">
    <img alt="" width="37" height="37" src="/brand.svg"/><span>CS-Mentor</span>
  </Link>
}

function ThemeButton() {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === 'dark')
  const toggle = () => {
    const next = dark ? 'light' : 'dark'
    localStorage.setItem('csm.theme', next)
    document.documentElement.dataset.theme = next
    setDark(!dark)
  }
  const label = dark ? '切换浅色模式' : '切换深色模式'
  return <button type="button" className="icon-btn" aria-label={label} title={label} onClick={toggle}>
    {dark ? <Sun size={19}/> : <Moon size={19}/>}
  </button>
}

function Sidebar({ onTrace, close }: { onTrace: () => void; close?: () => void }) {
  const recent = useTrace(state => state.recent.length)
  return <div className="rail">
    <div className="rail-logo"><Brand/>{close && <button className="icon-btn" aria-label="关闭导航" onClick={close}><X size={19}/></button>}</div>
    <nav aria-label="学习导航" onClick={close}>
      {['学习空间', '我的资源'].map((title, index) => <div key={title} className="rail-group">
        <div className="rail-label">{title}</div>
        {(index ? navigation.slice(5) : navigation.slice(0, 5)).map(({ to, label, icon: Icon }) =>
          <NavLink key={to} to={to} end title={label} aria-label={label} className="rail-page">
            <Icon size={19}/><span>{label}</span>
          </NavLink>
        )}
      </div>)}
    </nav>
    <div className="rail-bottom">
      <FocusTimer/>
      <button type="button" className="rail-trace" aria-label="Agent 运行记录" title="Agent 运行记录" onClick={onTrace}>
        <Activity size={18}/><span>Agent 运行记录</span>{recent ? <b>{recent}</b> : <ChevronRight size={15}/>}
      </button>
    </div>
  </div>
}

function OverlayPanel({ kind, close, children }: { kind: Overlay; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    dialog.querySelector('input')?.focus()
    return () => dialog.close()
  }, [])
  const names = { menu: '主导航', trace: 'Agent 运行记录', search: '搜索知识点', user: '账户菜单', review: '复习提醒' }
  return <dialog ref={ref} aria-label={names[kind]} className={'sheet sheet-' + kind}
    onCancel={close} onClick={event => { if (event.target === event.currentTarget) close() }}>
    <div className="sheet-inner">{children}</div>
  </dialog>
}

function SearchBox({ workspace, close }: { workspace: Workspace; close: () => void }) {
  const [query, setQuery] = useState('')
  const [cursor, setCursor] = useState(0)
  const navigate = useNavigate()
  const keyword = query.trim().toLowerCase()
  const matches = workspace.nodes.filter(node =>
    [node.name, node.code, subjects[node.subject], ...node.key_concepts].join(' ').toLowerCase().includes(keyword)
  )
  const results = matches.map(node => ({
    title: node.name, meta: subjects[node.subject], path: '/tutor?node_code=' + encodeURIComponent(node.code), icon: BookOpen,
  }))
  const index = Math.min(cursor, Math.max(0, results.length - 1))
  useEffect(() => {
    document.getElementById('topic-choice-' + index)?.scrollIntoView({ block: 'nearest' })
  }, [index])
  return <>
    <form className="finder" onSubmit={event => {
      event.preventDefault()
      if (results[index]) { navigate(results[index].path); close() }
    }}>
      <Search size={21}/>
      <input type="search" value={query} role="combobox" aria-expanded="true" aria-controls="topic-results"
        aria-activedescendant={results.length ? 'topic-choice-' + index : undefined}
        onChange={e => { setQuery(e.target.value); setCursor(0) }}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing || !results.length || !['ArrowDown', 'ArrowUp'].includes(e.key)) return
          e.preventDefault()
          setCursor((index + (e.key === 'ArrowUp' ? -1 : 1) + results.length) % results.length)
        }} aria-label="搜索知识点" placeholder="输入知识点、学科或关键词"/>
      <button type="button" className="icon-btn" aria-label="关闭搜索" onClick={close}><X size={18}/></button>
    </form>
    <div className="choice-list" role="listbox" id="topic-results" aria-label="知识点">
      {results.map((result, i) => <Link key={result.path} role="option" id={'topic-choice-' + i}
        aria-selected={i === index} tabIndex={-1} to={result.path} onMouseMove={() => setCursor(i)} onClick={close}>
        <result.icon size={16}/><span>{result.title}</span><small>{result.meta}</small>
      </Link>)}
      {!results.length && <p className="muted" role="status">{workspace.loading ? '正在读取知识点…' : workspace.error ? '知识点加载失败，请稍后重试。' : '没有找到相关知识点，试试其他关键词。'}</p>}
    </div>
    <div className="choice-help"><span>↑ ↓ 选择</span><span>Enter 打开答疑</span><span>Esc 关闭</span></div>
  </>
}

function ReviewAlerts({ workspace, close }: { workspace: Workspace; close: () => void }) {
  return <>
    <div className="sheet-caption"><h2>复习提醒</h2>
      <button type="button" className="icon-btn" aria-label="关闭复习提醒" onClick={close}><X size={17}/></button></div>
    <div className="choice-list">
      {workspace.due.map(item => {
        const node = workspace.nodes.find(n => n.id === item.knowledge_node_id)
        return node && <Link to={'/quiz?node_code=' + encodeURIComponent(node.code)} key={node.id} onClick={close}>
          <span>{node.name}<small>掌握度 {Math.round(item.mastery_score * 100)}%</small></span><ChevronRight size={16}/>
        </Link>
      })}
      {!workspace.due.length && <p className="muted">{workspace.loading ? '正在读取复习记录…' : workspace.error ? '部分复习数据未加载。' : '暂时没有到期的复习任务。'}</p>}
    </div>
  </>
}

function UserMenu({ close }: { close: () => void }) {
  const { demo, user, logout } = useSession()
  return <div className="user-menu">
    <div><strong>{demo ? '小林同学' : user?.username}</strong><small>{demo ? '演示模式 · 数据保存在本机' : user?.email}</small></div>
    <Link to="/account" onClick={close}><CircleUserRound size={17}/>学习画像</Link>
    {demo ? <Link to="/login"><LogIn size={17}/>登录 / 注册</Link> :
      <button onClick={logout}><LogOut size={17}/>退出登录</button>}
  </div>
}

function WorkspaceShell({ title }: { title: string }) {
  const { user, demo, token } = useSession()
  const location = useLocation()
  // Only return to a protected deep link on an unauthenticated first visit.
  // Signing out must never carry another account's task or session into the next login.
  const loginState = useRef(!token && !demo ? { from: location.pathname + location.search } : null)
  const workspace = useWorkspace()
  const [compact, setCompact] = useState(() => localStorage.getItem('csm.compact') === '1')
  const [overlay, setOverlay] = useState<Overlay | null>(null)
  const close = () => setOverlay(null)
  useEffect(() => { close() }, [location.key])
  useEffect(() => {
    function handleKey(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        if (!document.querySelector('dialog[open]') || overlay === 'search') setOverlay(overlay === 'search' ? null : 'search')
      }
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [overlay])
  if (!token && !demo) return <Navigate to="/login" state={loginState.current} replace />
  const showTrace = () => setOverlay('trace')
  const avatar = demo ? '小林同学' : user?.username || '学习者'
  return <div className={'shell' + (compact ? ' is-compact' : '')}>
    <aside className="rail-wrap"><Sidebar onTrace={showTrace}/></aside>
    <header className="bar">
      <button className="icon-btn mobile-trigger" aria-label="打开导航" onClick={() => setOverlay('menu')}><Menu size={21}/></button>
      <button className="icon-btn rail-trigger" aria-label={compact ? '展开侧栏' : '收起侧栏'} onClick={() => {
        localStorage.setItem('csm.compact', compact ? '0' : '1')
        setCompact(!compact)
      }}><PanelLeft size={19}/></button>
      <span className="bar-divider"/><strong className="bar-title">{title}</strong>
      <button className="bar-search" aria-label="搜索知识点" onClick={() => setOverlay('search')}>
        <Search size={16}/><span>搜索知识点</span><kbd>{navigator.platform.includes('Mac') ? '⌘ K' : 'Ctrl K'}</kbd>
      </button>
      <ThemeButton/>
      <button className="icon-btn alarm" aria-label={'复习提醒，' + workspace.due.length + ' 个待复习考点'} title="复习提醒" onClick={() => setOverlay('review')}>
        <Bell size={19}/>{workspace.due.length > 0 && <i/>}
      </button>
      <span className="bar-divider"/>
      <button className="bar-user" aria-label="账户菜单" onClick={() => setOverlay('user')}>
        {demo ? <img alt="" width="34" height="34" src="/avatar.svg"/> : <b>{Array.from(avatar)[0].toUpperCase()}</b>}
        <span>{avatar}{demo && <small>演示模式</small>}</span><ChevronDown size={15}/>
      </button>
    </header>
    <main className="content"><Suspense fallback={<Pending/>}><Outlet/></Suspense></main>
    {overlay && <OverlayPanel key={overlay} kind={overlay} close={close}>
      {overlay === 'menu' && <Sidebar close={close} onTrace={showTrace}/>}
      {overlay === 'trace' && <Inspector onClose={close}/>}
      {overlay === 'user' && <UserMenu close={close}/>}
      {overlay === 'review' && <ReviewAlerts workspace={workspace} close={close}/>}
      {overlay === 'search' && <SearchBox workspace={workspace} close={close}/>}
    </OverlayPanel>}
  </div>
}

function Pending() {
  return <p className="route-loading" role="status">正在加载…</p>
}

export default function App() {
  const { pathname } = useLocation()
  const title = navigation.find(item => item.to === pathname.replace(/(.+)\/$/, '$1'))?.label || '登录与注册'
  useEffect(() => {
    document.title = title + ' · CS-Mentor'
    window.scrollTo(0, 0)
  }, [pathname])
  return <Routes>
    <Route path="login" element={<div className="auth-shell">
      <header className="auth-topbar"><Brand/><ThemeButton/></header>
      <Suspense fallback={<Pending/>}><Account/></Suspense>
    </div>}/>
    <Route element={<WorkspaceShell title={title}/>}>
      <Route index element={<Dashboard/>}/>
      <Route path="planner" element={<Planner/>}/>
      <Route path="tutor" element={<Tutor/>}/>
      <Route path="quiz" element={<Quiz/>}/>
      <Route path="interview" element={<Interview/>}/>
      <Route path="library" element={<Library/>}/>
      <Route path="account" element={<Account/>}/>
    </Route>
    <Route path="*" element={<Navigate to="/" replace/>}/>
  </Routes>
}
