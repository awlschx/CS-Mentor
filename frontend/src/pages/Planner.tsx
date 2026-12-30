import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  BookOpen, CalendarDays, Check, ChevronDown, ChevronRight, Clock3, FilePenLine,
  ListChecks, MessageSquareText, NotebookPen, Plus, RotateCcw, Sparkles, Target,
} from 'lucide-react'
import { planWeek } from '../workspace'
import { api, ApiError, saveTrace, subjects, useSession } from '../lib'
import { activateDemoPlan, createDemoPlan, demoNodes, flattenTree, lessonLink, useDashboardDemoPlan, type PlanRead, type StudyNode } from './planData'
import { errorText, StudyFeedback } from './StudyFeedback'
import './planner-quiz.css'

type Profile = { target_role: string; weekly_hours: number; learning_goal: string | null }
type Draft = { plan: PlanRead; changed: string[] }
const suggestions = ['第一周学时太满，放缓节奏', '增加 Agent 检索与数据库并发练习']

function readDraft(key: string): Draft | null {
  try { return JSON.parse(sessionStorage.getItem(key) || 'null') as Draft | null } catch { return null }
}

function demoProfile(): Partial<Profile> {
  try { return JSON.parse(localStorage.getItem('csm.demo.profile') || '{}') as Partial<Profile> } catch { return {} }
}

function NewPlan({ profile, onSubmit, onCancel, busy }: {
  profile: Partial<Profile>
  onSubmit: (goal: string, weeks: number, hours: number) => void
  onCancel?: () => void
  busy: boolean
}) {
  const [weeks, setWeeks] = useState('4')
  const [hours, setHours] = useState(String(profile.weekly_hours || 10))
  const [goal, setGoal] = useState(profile.learning_goal || `准备${profile.target_role || 'Agent 应用工程师'}面试，强化核心考点与项目实践。`)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (goal.trim()) onSubmit(goal.trim(), Number(weeks), Number(hours))
  }

  return <form className="panel study-new" onSubmit={submit}>
    <fieldset disabled={busy}>
      <h2>制定新计划</h2>
      <label className="field">学习目标
        <textarea required rows={4} maxLength={1000} placeholder="准备哪些面试？想攻克哪些难点？"
          value={goal} onChange={e => setGoal(e.target.value)}/>
      </label>
      <div className="study-fields">
        <label className="field">计划周期（周）
          <input type="number" min="1" required value={weeks} onChange={e => setWeeks(e.target.value)}/>
        </label>
        <label className="field">每周投入（小时）
          <input type="number" min="1" max="120" required value={hours} onChange={e => setHours(e.target.value)}/>
        </label>
      </div>
      <div className="study-actions">
        {onCancel && <button type="button" className="btn" onClick={onCancel}>返回当前计划</button>}
        <button className="btn primary" disabled={!goal.trim()}><Sparkles size={16}/>生成计划草稿</button>
      </div>
    </fieldset>
    <aside>
      <span className="study-kicker"><CalendarDays size={17}/>预计总投入</span>
      <strong>{weeks && hours ? Number(hours) * Number(weeks) : '—'} <small>小时</small></strong>
      <p>先查看每周安排，再决定是否调整。确认后，新计划会出现在学习总览。</p>
      <Link to="/account" className="study-link">调整学习画像<ChevronRight size={15}/></Link>
    </aside>
  </form>
}

function PlanSummary({ plan }: { plan: PlanRead }) {
  const currentDraft = plan.status === 'draft'
  const count = plan.items.filter(item => item.status === 'completed').length
  const rate = Math.round(count * 100 / (plan.items.length || 1))
  return <section className="panel study-summary">
    <div>
      <div className="study-title">
        <h2>{plan.title}</h2>
        <span className={'study-badge ' + (currentDraft ? 'amber' : '')}>
          {currentDraft ? '待确认' : rate === 100 ? '已完成' : '进行中'} · 第 {plan.version} 版
        </span>
      </div>
      {plan.goal_summary && <p>{plan.goal_summary}</p>}
      <div className="study-meta">
        <span><CalendarDays size={15}/>{plan.target_weeks} 周</span>
        <span><Clock3 size={15}/>每周 {plan.weekly_hours} 小时</span>
        <span><ListChecks size={15}/>{currentDraft ? `${plan.items.length} 项任务` : `已完成 ${count} / ${plan.items.length} 项`}</span>
        {plan.confirmed_at && <span>{new Date(plan.confirmed_at).toLocaleDateString('zh-CN')} 生效</span>}
      </div>
    </div>
    {!currentDraft && <div className="study-progress" role="progressbar" aria-valuenow={rate} aria-label="整体完成度">
      <svg viewBox="0 0 100 100" aria-hidden="true">
        <circle cx="50" cy="50" r="45" stroke="var(--accent-soft)"/>
        <circle cx="50" cy="50" r="45" pathLength="100" stroke="var(--accent)" strokeLinecap="round"
          strokeDasharray={`${rate} 100`} transform="rotate(-90 50 50)"/>
      </svg>
      <strong>{rate}<small>%</small></strong>
      <span>总进度</span>
    </div>}
  </section>
}

function Roadmap({ plan, nodes, changed }: { plan: PlanRead; nodes: StudyNode[]; changed: string[] }) {
  const active = plan.status === 'active'
  const currentWeek = active ? planWeek(plan) : 1
  const weeks = [...new Set(plan.items.map(item => item.week_number))].sort((a, b) => a - b)
  const [week, setWeek] = useState(weeks.find(w => w >= currentWeek) ?? weeks.at(-1))
  const tasks = plan.items.filter(item => item.week_number === week).sort((a, b) => a.order_index - b.order_index)
  const hours = Number(tasks.reduce((total, item) => total + item.estimated_hours, 0).toFixed(1))
  if (!week) return <StudyFeedback tone="warning">当前计划中还没有学习任务。</StudyFeedback>

  return <div className="study-route">
    <nav className="panel study-weeks" aria-label="按周查看学习任务">
      <h2>每周安排</h2>
      {weeks.map(w => {
        const items = plan.items.filter(item => item.week_number === w)
        const done = items.filter(item => item.status === 'completed').length
        const updated = items.some(item => changed.includes(item.knowledge_node_id))
        return <button key={w} aria-current={w === week ? 'step' : undefined} onClick={() => setWeek(w)}>
          <span className="study-week-label">第 {w} 周
            {active && w === currentWeek && <small>本周</small>}
            {updated && <small>有调整</small>}
          </span>
          <span className="study-count">{active ? `${done} / ${items.length}` : `${items.length} 项`}</span>
          {done === items.length ? <Check size={15}/> : <ChevronRight size={15}/>}
        </button>
      })}
    </nav>
    <section className="panel study-roadmap">
      <div className="study-week-head">
        <h2>第 {week} 周</h2>
        <span>{tasks.length} 项任务 · 预计 {hours} 小时</span>
        <select aria-label="切换周次" value={week} onChange={e => setWeek(Number(e.target.value))}>
          {weeks.map(w => <option key={w} value={w}>第 {w} 周{active && w === currentWeek ? '（本周）' : ''}</option>)}
        </select>
      </div>
      <ol className="study-timeline">
        {tasks.map((item, i) => {
          const node = nodes.find(entry => entry.id === item.knowledge_node_id)
          const status = item.status
          const hasGoals = item.reason || item.learning_objectives.length > 0
          return <li key={item.id} className={'study-task ' + status}>
            <span className="study-marker">{status === 'completed' ? <Check size={15}/> : i + 1}</span>
            <div>
              <div className="study-title">
                <h3>{node?.name || '知识点信息待加载'}</h3>
                {active && <span className={'study-badge ' + status}>{status === 'completed' ? '已完成' : status === 'in_progress' ? '进行中' : '待学习'}</span>}
                {changed.includes(item.knowledge_node_id) && <span className="study-badge amber">本次调整</span>}
              </div>
              <div className="study-meta">
                {node && <span>{subjects[node.subject] || node.subject}</span>}
                <span><Clock3 size={13}/>{item.estimated_hours} 小时</span>
                <span><Target size={13}/>目标掌握度 {Math.round(item.target_mastery * 100)}%</span>
              </div>
              {hasGoals && <details className="study-details">
                <summary>排课理由与学习目标<ChevronDown size={14}/></summary>
                {item.reason && <p>{item.reason}</p>}
                {item.learning_objectives.length > 0 && <ul>{item.learning_objectives.map((goal, j) => <li key={j}>{goal}</li>)}</ul>}
              </details>}
            </div>
            {node && active && <div className="study-task-links">
              <Link className="btn" to={lessonLink('/quiz', node, item, plan)}><NotebookPen size={15}/>测验</Link>
              <Link className={status === 'in_progress' ? 'btn primary' : 'btn'} to={lessonLink('/tutor', node, item, plan)}>
                <BookOpen size={15}/>{status === 'completed' ? '复习' : status === 'in_progress' ? '继续学习' : '去学习'}
              </Link>
            </div>}
          </li>
        })}
      </ol>
    </section>
  </div>
}

function Review({ plan, busy, onReview }: {
  plan: PlanRead
  busy: boolean
  onReview: (approved: boolean, feedback?: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [feedback, setFeedback] = useState('')
  return <section className="panel study-review">
    <div className="study-review-head">
      <h2><FilePenLine size={19}/>确认每周安排</h2>
      <div className="study-actions">
        <button className="btn" disabled={busy} aria-expanded={editing} onClick={() => setEditing(!editing)}>
          <MessageSquareText size={15}/>{editing ? '收起修改意见' : '提出修改'}
        </button>
        {!editing && <button className="btn primary" disabled={busy} onClick={() => onReview(true)}><Check size={16}/>确认并激活计划</button>}
      </div>
    </div>
    {editing && <fieldset disabled={busy}>
      <label className="field">修改意见
        <textarea rows={2} maxLength={2000} value={feedback} onChange={e => setFeedback(e.target.value)}
          placeholder="哪些任务需要提前或推迟？"/>
      </label>
      <div className="study-suggestions">
        {suggestions.map(text => <button key={text} type="button" onClick={() => setFeedback(text)}>{text}</button>)}
        <button className="btn" disabled={!feedback.trim()} onClick={() => onReview(false, feedback.trim())}>
          <RotateCcw size={15}/>重新安排
        </button>
      </div>
    </fieldset>}
    {plan.feedback_history.length > 0 && <details className="study-details">
      <summary>查看修改记录（{plan.feedback_history.length}）<ChevronDown size={14}/></summary>
      {plan.feedback_history.map((entry, index) => <p key={index}>第 {entry.version} 版 · {entry.feedback || '调整计划安排'}</p>)}
    </details>}
  </section>
}

export default function Planner() {
  const { user, demo } = useSession()
  const cache = useQueryClient()
  const draftKey = `csm.plan.draft.${demo ? 'demo' : user?.id || 'account'}`
  const [draft, setDraft] = useState<Draft | null>(() => readDraft(draftKey))
  const [creating, setCreating] = useState(false)
  const [busy, setBusy] = useState('')
  const [showActive, setShowActive] = useState(false)
  const [message, setMessage] = useState('')
  const [failure, setFailure] = useState('')
  const demoPlan = useDashboardDemoPlan()
  const current = useQuery({ queryKey: ['plan'], enabled: !demo, retry: false, queryFn: async () => {
    try { return await api<PlanRead>('/plans/current') } catch (error) {
      if (error instanceof ApiError && error.status === 404) return null
      throw error
    }
  } })
  const tree = useQuery({ queryKey: ['tree'], enabled: !demo, queryFn: () => api<{ tree: StudyNode[] }>('/knowledge/tree') })
  const profile = useQuery({ queryKey: ['profile'], enabled: !demo, queryFn: () => api<{ profile: Profile }>('/profile') })
  const active = demo ? demoPlan : current.data
  const plan = showActive && active ? active : draft?.plan ?? active
  const isDraft = plan?.status === 'draft'
  const nodes = demo ? demoNodes : flattenTree(tree.data?.tree ?? [])

  function storeDraft(value: Draft | null) {
    setDraft(value)
    if (value) sessionStorage.setItem(draftKey, JSON.stringify(value))
    else sessionStorage.removeItem(draftKey)
  }
  async function generate(goal: string, weeks: number, hours: number) {
    if (busy) return
    setBusy('generate'); setMessage(''); setFailure('')
    try {
      const next = demo ? createDemoPlan(goal, weeks, hours) : await api<PlanRead>('/plans/generate', {
        method: 'POST', body: JSON.stringify({ learning_goal: goal, target_weeks: weeks, weekly_hours: hours }),
      })
      storeDraft({ plan: next, changed: [] }); setCreating(false); setShowActive(false)
      saveTrace('生成学习计划', { plan_id: next.id, version: next.version, node: 'human_review', tasks: next.items.length, mode: demo ? 'demo' : 'api' })
    } catch (error) { setFailure(errorText(error)) } finally { setBusy('') }
  }
  async function review(approved: boolean, feedback = '') {
    if (busy || !draft || (!approved && !feedback.trim())) return
    const previous = draft.plan
    setBusy(approved ? 'approve' : 'revise'); setMessage(''); setFailure('')
    try {
      let next: PlanRead
      if (demo) {
        const now = new Date().toISOString()
        if (approved) {
          next = { ...previous, status: 'active', confirmed_at: now, updated_at: now }
          activateDemoPlan(next)
        } else {
          // Move a later task out of the busiest week when the learner requests a gentler start.
          const items = previous.items.map(item => ({ ...item }))
          const lighten = /放缓|太满|减少|减轻/.test(feedback)
          if (lighten) {
            const movable = items.filter(item => item.week_number === 1).at(-1)
            if (movable && previous.target_weeks > 1) movable.week_number = 2
            else if (movable) movable.estimated_hours = Math.max(0.5, movable.estimated_hours - 0.5)
          } else {
            const matched = items.find(item => {
              const node = demoNodes.find(entry => entry.id === item.knowledge_node_id)
              return node && (feedback.includes(subjects[node.subject]) || node.key_concepts.some(term => feedback.toLowerCase().includes(term.toLowerCase())))
            }) || items[0]
            if (matched) {
              matched.week_number = 1
              matched.reason = `根据本轮学习偏好调整：${feedback.trim()}`
              matched.learning_objectives = [...matched.learning_objectives, `围绕「${feedback.trim()}」补充一次专项练习`]
            }
          }
          next = { ...previous, items, version: previous.version + 1, updated_at: now, feedback_history: [...previous.feedback_history, { version: previous.version, feedback: feedback.trim() }] }
        }
      } else next = await api<PlanRead>(`/plans/${previous.id}/review`, { method: 'POST', body: JSON.stringify({ approved, feedback: approved ? null : feedback.trim() }) })
      if (approved) {
        if (!demo) cache.setQueryData(['plan'], next)
        storeDraft(null); void cache.invalidateQueries({ queryKey: ['plan'] }); setMessage('学习计划已生效，可以开始第一项任务。')
      } else {
        const changed = next.items.filter(item => {
          const old = previous.items.find(entry => entry.knowledge_node_id === item.knowledge_node_id)
          return !old || old.week_number !== item.week_number || old.estimated_hours !== item.estimated_hours
            || old.reason !== item.reason || old.target_mastery !== item.target_mastery
            || JSON.stringify(old.learning_objectives) !== JSON.stringify(item.learning_objectives)
        }).map(item => item.knowledge_node_id)
        storeDraft({ plan: next, changed })
        setMessage(`已生成第 ${next.version} 版草稿，请核对本轮调整。`)
      }
      saveTrace(approved ? '激活学习计划' : '重排学习计划', { plan_id: next.id, version: next.version, status: next.status, node: approved ? 'END' : 'human_review', mode: demo ? 'demo' : 'api' })
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        storeDraft(null); await current.refetch(); setMessage('计划状态已更新，已重新获取当前生效计划。')
      } else setFailure(errorText(error))
    } finally { setBusy('') }
  }

  function toggleDraft() {
    setShowActive(!showActive)
    setMessage('')
    setFailure('')
  }
  const configuring = creating || (!plan && !current.isPending && !current.isError)

  return <div className="study-page">
    <header className="page-heading">
      <div>
        <h1>学习计划</h1>
        <p>{configuring ? '设定学习目标和每周可用时间，生成一份可调整的草稿。'
          : isDraft ? '逐周核对草稿，确认后再启用新计划。' : '按周查看任务，测验达到目标掌握度后自动完成任务。'}</p>
      </div>
      {!creating && draft && active && <button className="btn" disabled={!!busy} onClick={toggleDraft}>
        <FilePenLine size={16}/>{showActive ? '查看草稿' : '查看当前计划'}
      </button>}
      {!creating && active && !draft && <button className="btn" onClick={() => { setCreating(true); setMessage(''); setFailure('') }}>
        <Plus size={16}/>制定新计划
      </button>}
    </header>
    {message && <StudyFeedback tone="success">{message}</StudyFeedback>}
    {failure && <StudyFeedback tone="warning">{failure}</StudyFeedback>}
    {busy && <StudyFeedback>{busy === 'approve' ? '正在启用学习计划…' : busy === 'generate' ? '正在根据你的目标安排每周任务…' : '正在按修改意见重新安排任务…'}</StudyFeedback>}
    {!demo && !draft && current.isPending ? <StudyFeedback>正在加载当前计划…</StudyFeedback>
      : !demo && !draft && current.isError ? <StudyFeedback tone="warning">{errorText(current.error)}
        <button className="study-link" onClick={() => void current.refetch()}>重试</button>
      </StudyFeedback>
      : creating || !plan ? !demo && profile.isPending ? <StudyFeedback>正在读取学习画像…</StudyFeedback> :
        <NewPlan profile={demo ? demoProfile() : profile.data?.profile || {}} busy={!!busy}
          onSubmit={generate} onCancel={plan ? () => { setCreating(false); setFailure('') } : undefined}/>
      : <>
        <PlanSummary plan={plan}/>
        {isDraft && <Review key={plan.version} plan={plan} busy={!!busy} onReview={review}/>}
        {!demo && tree.isError && <StudyFeedback tone="warning">知识点目录加载失败。
          <button className="study-link" onClick={() => void tree.refetch()}>重新加载</button>
        </StudyFeedback>}
        <Roadmap key={plan.id + '-' + plan.version} plan={plan} nodes={nodes} changed={isDraft ? draft?.changed ?? [] : []}/>
      </>}
  </div>
}
