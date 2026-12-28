import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  Activity, BriefcaseBusiness, Database, FolderOpen, LayoutDashboard, LogIn, Menu, Mic,
  Moon, NotebookPen, PanelRightClose, PanelRightOpen, Route, SlidersHorizontal, Sun, Trash2, Waypoints, X,
} from 'lucide-react'
import { Link, Navigate, NavLink, Outlet, Route as RouterRoute, Routes, useLocation } from 'react-router-dom'
import { api, useSession, useTrace } from './lib'
import { useWorkspace } from './workspace'
import Account from './pages/Account'
import Dashboard from './pages/Dashboard'
import Interview from './pages/Interview'
import Library from './pages/Library'
import Planner from './pages/Planner'
import Quiz from './pages/Quiz'
import Tutor from './pages/Tutor'

type Theme = 'light' | 'dark'
const themeKey = 'csm.theme'

interface SystemHealth {
  postgres_connected: boolean
  pgvector_enabled: boolean
  redis_connected: boolean
  llm_mode: string
  embedding_mode: string
  rerank_mode: string
  stats: { knowledge_nodes: number; kb_documents: number; kb_chunks: number }
}

const navItems = [
  { to: '/', label: '学习总览', icon: LayoutDashboard, end: true },
  { to: '/planner', label: '学习计划', icon: Route },
  { to: '/tutor', label: '图谱与答疑', icon: Waypoints },
  { to: '/quiz', label: '自适应练习', icon: NotebookPen },
  { to: '/interview', label: '模拟面试', icon: Mic },
]

const secondaryNav = [
  { to: '/library', label: '知识库管理', icon: FolderOpen },
  { to: '/account', label: '学习画像', icon: SlidersHorizontal },
]

const pageTitles: Record<string, string> = {
  '/': 'CS-Mentor · 学习总览',
  '/planner': 'CS-Mentor · 学习计划 (HITL)',
  '/tutor': 'CS-Mentor · 知识图谱与答疑',
  '/quiz': 'CS-Mentor · 自适应练习',
  '/interview': 'CS-Mentor · 模拟面试',
  '/library': 'CS-Mentor · 知识库管理',
  '/account': 'CS-Mentor · 学习画像',
  '/login': 'CS-Mentor · 登录与注册',
}

function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    const saved = localStorage.getItem(themeKey)
    if (saved === 'light' || saved === 'dark') return saved
    return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  })
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    document.documentElement.classList.toggle('dark', theme === 'dark')
    localStorage.setItem(themeKey, theme)
  }, [theme])
  return [theme, () => setTheme(current => (current === 'dark' ? 'light' : 'dark'))]
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function TraceSummary({ data }: { data: unknown }) {
  if (!isRecord(data)) return null
  if ('rewritten_query' in data || 'vector_candidates' in data) {
    const keywords = Array.isArray(data.extracted_keywords) ? data.extracted_keywords.map(String) : []
    const sufficient = Boolean(data.evidence_sufficient)
    return <div className="trace-kv">
      {typeof data.original_query === 'string' && <div className="trace-row"><span>原始问题</span><b>{data.original_query}</b></div>}
      {typeof data.rewritten_query === 'string' && data.rewritten_query !== data.original_query && (
        <div className="trace-row"><span>改写查询</span><b>{data.rewritten_query}</b></div>
      )}
      <div className="trace-row"><span>检索耗时</span><b>{String(data.latency_ms ?? 0)} ms · {String(data.rerank_mode ?? 'RRF')}</b></div>
      <div className="trace-tags">
        <span className="trace-tag vec">Vector 候选 {String(data.vector_candidates ?? 0)}</span>
        <span className="trace-tag fts">FTS 候选 {String(data.fts_candidates ?? 0)}</span>
        <span className={`trace-tag ${sufficient ? 'ok' : 'warn'}`}>{sufficient ? '证据充分' : '低置信兜底'}</span>
        {keywords.slice(0, 5).map(word => <span className="trace-tag" key={word}>{word}</span>)}
      </div>
    </div>
  }
  if ('plan_id' in data) {
    return <div className="trace-kv">
      <div className="trace-row"><span>状态图节点</span><b>{String(data.node ?? 'human_review')}</b></div>
      <div className="trace-row"><span>计划版本</span><b>V{String(data.version ?? 1)}</b></div>
      {data.tasks !== undefined && <div className="trace-row"><span>编排任务数</span><b>{String(data.tasks)} 项</b></div>}
    </div>
  }
  if ('mastery_after' in data) {
    const before = Math.round(Number(data.mastery_before ?? 0) * 100)
    const after = Math.round(Number(data.mastery_after ?? 0) * 100)
    return <div className="trace-kv">
      <div className="trace-row"><span>判卷得分</span><b>{String(data.score ?? 0)} / 100</b></div>
      <div className="trace-row"><span>掌握度跃迁</span><b>{before}% → {after}%</b></div>
      {Boolean(data.next_action) && <div className="trace-row"><span>后续建议</span><b>{String(data.next_action)}</b></div>}
    </div>
  }
  if ('question_id' in data) {
    const chunks = Array.isArray(data.source_chunk_ids) ? data.source_chunk_ids.length : 0
    return <div className="trace-kv">
      <div className="trace-row"><span>目标考点</span><b>{String(data.node_code ?? '')}</b></div>
      <div className="trace-row"><span>匹配难度</span><b>L{String(data.difficulty ?? 3)} · 溯源切片 {chunks}</b></div>
    </div>
  }
  return null
}

function InspectorDrawer({ onClose }: { onClose: () => void }) {
  const { demo } = useSession()
  const { recent } = useTrace()
  const health = useQuery({
    queryKey: ['health'],
    enabled: !demo,
    queryFn: () => api<SystemHealth>('/system/health'),
    staleTime: 45_000,
  })
  const h = health.data
  return <aside className="inspector" aria-label="Agent 运行透视抽屉">
    <div className="inspector-head">
      <div className="inspector-head-title"><Activity size={17} /><h2>Agent 运行透视</h2></div>
      <div style={{ display: 'flex', gap: 6 }}>
        {recent.length > 0 && (
          <button type="button" className="icon-btn" title="清空运行轨迹" aria-label="清空运行轨迹" onClick={() => useTrace.setState({ recent: [] })}>
            <Trash2 size={15} />
          </button>
        )}
        <button type="button" className="icon-btn" aria-label="收起透视抽屉" onClick={onClose}><PanelRightClose size={16} /></button>
      </div>
    </div>
    <div className="inspector-body">
      <section className="inspector-card">
        <div className="inspector-card-head"><strong><Database size={13} />运行环境与检索引擎</strong><span>{demo ? '本地演示' : 'FastAPI'}</span></div>
        {demo ? <div className="health-grid">
          <div className="health-item"><span>运行模式</span><b><i className="status-dot warn" />浏览器沙盒演示</b></div>
          <div className="health-item"><span>知识检索</span><b>本地 Markdown 切片</b></div>
          <div className="health-item"><span>状态编排</span><b>HITL 草稿与版本模拟</b></div>
          <div className="health-item"><span>掌握度追踪</span><b>EMA 本地持久化</b></div>
        </div> : <div className="health-grid">
          <div className="health-item"><span>PostgreSQL / Vector</span><b><i className={`status-dot ${h?.postgres_connected ? '' : 'warn'}`} />{h ? (h.pgvector_enabled ? 'pgvector 就绪' : h.postgres_connected ? '已连接' : '未连接') : '检测中…'}</b></div>
          <div className="health-item"><span>Redis 缓存</span><b><i className={`status-dot ${h?.redis_connected ? '' : 'warn'}`} />{h ? (h.redis_connected ? '已连接' : '未连接') : '检测中…'}</b></div>
          <div className="health-item"><span>LLM 模式</span><b>{h?.llm_mode?.split(' ')[0] || '待读取'}</b></div>
          <div className="health-item"><span>索引统计</span><b>{h ? `${h.stats.knowledge_nodes} 节点 / ${h.stats.kb_chunks} 切片` : '—'}</b></div>
        </div>}
      </section>
      {recent.length === 0 ? <div className="inspector-empty">
        在学习计划、Tutor 答疑、自适应练习或知识库中触发操作后，这里将实时展示 Query 改写、双路召回、LangGraph 挂起节点与掌握度演化轨迹。
      </div> : recent.map((entry, index) => (
        <article className="inspector-card" key={entry.time + index}>
          <div className="inspector-card-head">
            <strong>{entry.title}</strong>
            <time>{new Date(entry.time).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</time>
          </div>
          <TraceSummary data={entry.data} />
          <details className="trace-raw">
            <summary>查看原始指标载荷</summary>
            <pre>{JSON.stringify(entry.data, null, 2)}</pre>
          </details>
        </article>
      ))}
    </div>
  </aside>
}

function WorkbenchShell({ theme, onToggleTheme }: { theme: Theme; onToggleTheme: () => void }) {
  const { user, demo, token } = useSession()
  const location = useLocation()
  const workspace = useWorkspace()
  const { recent } = useTrace()
  const [inspectorOpen, setInspectorOpen] = useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)

  useEffect(() => {
    setMobileMenuOpen(false)
  }, [location.pathname, location.search])

  if (!token && !demo) {
    return <Navigate to="/login" state={{ from: location }} replace />
  }

  const totalWeekTasks = workspace.thisWeek.length
  const weekPct = totalWeekTasks ? Math.round((workspace.complete / totalWeekTasks) * 100) : 0

  return <div className={`workbench ${inspectorOpen ? 'inspector-open' : ''}`}>
    {mobileMenuOpen && <div className="sidebar-backdrop" onClick={() => setMobileMenuOpen(false)} aria-hidden="true" />}
    <aside className={`sidebar ${mobileMenuOpen ? 'mobile-open' : ''}`} aria-label="主导航">
      <div className="sidebar-head">
        <Link to="/" className="brand-mark">
          <img src="/brand.svg" alt="" />
          <span>CS-Mentor<small>自适应学习与面试舱</small></span>
        </Link>
        <button type="button" className="icon-btn sidebar-close" aria-label="关闭导航菜单" onClick={() => setMobileMenuOpen(false)}>
          <X size={17} />
        </button>
      </div>

      <nav className="nav-section" aria-label="核心学习模块">
        <span className="nav-group-label">学习工作区</span>
        {navItems.map(item => {
          const Icon = item.icon
          return <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
            <Icon size={17} /><span>{item.label}</span>
          </NavLink>
        })}
      </nav>

      <nav className="nav-section" aria-label="知识库与设置">
        <span className="nav-group-label">资产与配置</span>
        {secondaryNav.map(item => {
          const Icon = item.icon
          return <NavLink key={item.to} to={item.to} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
            <Icon size={17} /><span>{item.label}</span>
          </NavLink>
        })}
      </nav>

      <div className="sidebar-foot">
        <div className="session-card">
          <div className="session-user">
            <strong>{demo ? '演示学习者' : user?.username || '已登录用户'}</strong>
            <small>{demo ? '本地演示数据' : user?.email || '在线同步已开启'}</small>
          </div>
          {demo && <Link to="/login" className="subtle-link" title="登录真实后端账号"><LogIn size={14} />登录</Link>}
        </div>
        <div className="sidebar-tools">
          <button type="button" className="btn" onClick={onToggleTheme} aria-label="切换深浅色主题">
            {theme === 'dark' ? <Sun size={14} /> : <Moon size={14} />}
            {theme === 'dark' ? '浅色主题' : '深色主题'}
          </button>
        </div>
      </div>
    </aside>

    <div className="stage-column">
      <header className="topbar">
        <div className="topbar-left">
          <button type="button" className="icon-btn mobile-menu-btn" aria-label="打开导航菜单" onClick={() => setMobileMenuOpen(true)}>
            <Menu size={18} />
          </button>
          <span className="role-pill"><BriefcaseBusiness size={13} />{workspace.role || 'Agent 应用工程师'}</span>
          <span className={`mode-pill ${demo ? 'demo' : ''}`}><i />{demo ? '演示模式' : '在线工作台'}</span>
        </div>

        <div className="topbar-right">
          {workspace.plan && (
            <Link to="/planner" className="topbar-progress" title="查看当前学习计划">
              <span>第 {workspace.week} 周 · {workspace.complete}/{totalWeekTasks}</span>
              <span className="topbar-bar"><i style={{ width: `${weekPct}%` }} /></span>
            </Link>
          )}
          <button
            type="button"
            className={`inspector-toggle ${inspectorOpen ? 'active' : ''}`}
            aria-expanded={inspectorOpen}
            onClick={() => setInspectorOpen(open => !open)}
          >
            <PanelRightOpen size={15} />
            <span>Agent 运行透视</span>
            {recent.length > 0 && <span className="trace-count">{recent.length}</span>}
          </button>
        </div>
      </header>

      <main className="main-stage">
        <Outlet />
      </main>
    </div>

    {inspectorOpen && <InspectorDrawer onClose={() => setInspectorOpen(false)} />}
  </div>
}

function AuthShell({ theme, onToggleTheme }: { theme: Theme; onToggleTheme: () => void }) {
  return <div className="auth-shell">
    <header className="auth-topbar">
      <Link to="/" className="brand-mark">
        <img src="/brand.svg" alt="" />
        <span>CS-Mentor<small>自适应学习与模拟面试 Agent</small></span>
      </Link>
      <button type="button" className="btn" onClick={onToggleTheme}>
        {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
        {theme === 'dark' ? '浅色' : '深色'}
      </button>
    </header>
    <Account />
  </div>
}

export default function App() {
  const [theme, toggleTheme] = useTheme()
  const location = useLocation()

  useEffect(() => {
    document.title = pageTitles[location.pathname] || 'CS-Mentor · 自适应学习工作台'
  }, [location.pathname])

  return <Routes>
    <RouterRoute path="/login" element={<AuthShell theme={theme} onToggleTheme={toggleTheme} />} />
    <RouterRoute element={<WorkbenchShell theme={theme} onToggleTheme={toggleTheme} />}>
      <RouterRoute index element={<Dashboard />} />
      <RouterRoute path="planner" element={<Planner />} />
      <RouterRoute path="tutor" element={<Tutor />} />
      <RouterRoute path="quiz" element={<Quiz />} />
      <RouterRoute path="interview" element={<Interview />} />
      <RouterRoute path="library" element={<Library />} />
      <RouterRoute path="account" element={<Account />} />
    </RouterRoute>
    <RouterRoute path="*" element={<Navigate to="/" replace />} />
  </Routes>
}
