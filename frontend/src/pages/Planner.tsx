import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ArrowRight, BookOpen, CalendarDays, Check, ChevronDown, CircleCheck, Clock3, Flag, ListChecks, Map, MessageSquare, Plus, Route, Sparkles, Target } from 'lucide-react'
import { api, ApiError, saveTrace, subjects, useSession } from '../lib'
import { activateDemoPlan, createDemoPlan, demoNodes, flattenTree, lessonLink, useDashboardDemoPlan, type PlanRead, type StudyNode } from './planData'
import { errorText, StudyFeedback } from './StudyFeedback'
import './planner-quiz.css'

type Profile = { target_role: string; weekly_hours: number; learning_goal: string | null }
type Draft = { plan: PlanRead; previousWeeks: Record<string, number> }
const suggestions = ['第一周学时太满，放缓节奏', '增加 Agent 检索与数据库并发练习']

function readDraft(key: string): Draft | null {
  try { return JSON.parse(sessionStorage.getItem(key) || 'null') as Draft | null } catch { return null }
}

function demoProfile(): Partial<Profile> {
  try { return JSON.parse(localStorage.getItem('csm.demo.profile') || '{}') as Partial<Profile> } catch { return {} }
}

function NewPlan({ profile, onSubmit, onCancel, busy }: {
  profile: Partial<Profile>; onSubmit: (goal: string, weeks: number, hours: number) => void; onCancel?: () => void; busy: boolean
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    onSubmit(String(data.get('goal')).trim(), Number(data.get('weeks')), Number(data.get('hours')))
  }
  return <form onSubmit={submit} className="panel study-card study-config">
    <div className="study-head"><div className="study-icon"><Route /></div><div><h2>制定学习计划</h2><p>根据你的目标、学时和知识点依赖安排每周任务。</p></div></div>
    <fieldset disabled={busy}>
      <label className="field">学习目标<textarea name="goal" required rows={3} maxLength={1000}
        defaultValue={profile.learning_goal || `准备${profile.target_role || 'Agent 应用工程师'}面试，强化核心考点与项目实践。`} /></label>
      <div className="form-grid"><label className="field">计划周期（周）<input name="weeks" type="number" min="1" step="1" required defaultValue={4} /></label>
      <label className="field">每周学时（小时）<input type="number" name="hours" min="1" max="120" step="1" required defaultValue={profile.weekly_hours || 10} /></label></div>
      <div className="study-actions">{onCancel && <button type="button" className="btn" onClick={onCancel}>返回当前计划</button>}
      <button className="btn primary" type="submit"><Sparkles size={16} />生成计划草稿</button></div>
    </fieldset>
  </form>
}

function Roadmap({ plan, nodes, previousWeeks }: { plan: PlanRead; nodes: StudyNode[]; previousWeeks: Record<string, number> }) {
  const weeks = [...new Set(plan.items.map(item => item.week_number))].sort((a, b) => a - b)
  const [closedWeeks, setClosedWeeks] = useState<number[]>([])
  const statusLabels: Record<string, string> = { pending: '待学习', in_progress: '进行中', completed: '已完成' }
  return <section className="study-roadmap" aria-label="按周学习路线">
    <div className="study-section-title"><h2>每周学习路线</h2><span>{plan.items.length} 个任务</span></div>
    {weeks.map(week => {
      const tasks = plan.items.filter(item => item.week_number === week).sort((a, b) => a.order_index - b.order_index)
      const collapsed = closedWeeks.includes(week)
      return <section key={week} className="panel study-week">
        <button type="button" className="study-week-head" aria-expanded={!collapsed} onClick={() => setClosedWeeks(collapsed ? closedWeeks.filter(n => n !== week) : [...closedWeeks, week])}>
          <span className="study-week-number">{String(week).padStart(2, '0')}</span><span>第 {week} 周</span>
          <small>{tasks.length} 个任务 · {Number(tasks.reduce((sum, item) => sum + item.estimated_hours, 0).toFixed(1))} h</small><ChevronDown size={17} className={collapsed ? 'study-closed' : ''} />
        </button>
        {!collapsed && <div className="study-week-items">{tasks.map(item => {
          const node = nodes.find(entry => entry.id === item.knowledge_node_id)
          const changed = plan.version > 1 && Object.keys(previousWeeks).length > 0 && previousWeeks[item.knowledge_node_id] !== week
          return <article className="study-task" key={item.id}>
            <span className={`study-dot ${item.status}`}>{item.status === 'completed' && <Check size={10}/>}</span>
            <div className="study-task-body"><div className="study-meta">
              {node && <span>{subjects[node.subject] || node.subject}</span>}
              {plan.status === 'active' && <span className={`study-status ${item.status}`}>{statusLabels[item.status] || item.status}</span>}
              {changed && <span className="study-change">本次调整</span>}</div>
              <h3>{node?.name || `知识点 ${item.knowledge_node_id}`}</h3>
              <div className="study-meta"><span><Clock3 size={13}/>{item.estimated_hours} 小时</span><span><Target size={13}/>目标掌握度 {Math.round(item.target_mastery * 100)}%</span></div>
              <details className="study-reason"><summary>排课理由与学习目标</summary>{item.reason && <p>{item.reason}</p>}<ul>{item.learning_objectives.map((goal, index) => <li key={index}>{goal}</li>)}</ul></details>
              {node && plan.status === 'active' && <div className="study-task-actions"><Link to={lessonLink('/tutor', node, item, plan)}><BookOpen size={14}/>进入精讲</Link><Link to={lessonLink('/quiz', node, item, plan)}>开始测验<ArrowRight size={13}/></Link></div>}
            </div>
          </article>
        })}</div>}
      </section>
    })}
  </section>
}

export default function Planner() {
  const { user, demo } = useSession()
  const cache = useQueryClient()
  const draftKey = `csm.plan.draft.${demo ? 'demo' : user?.id || 'account'}`
  const [draft, setDraft] = useState<Draft | null>(() => readDraft(draftKey))
  const [creating, setCreating] = useState(false)
  const [busy, setBusy] = useState('')
  const [feedback, setFeedback] = useState('')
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
  const plan = draft?.plan ?? active
  const isDraft = plan?.status === 'draft'
  const completed = plan?.items.filter(item => item.status === 'completed').length || 0
  const completion = plan?.items.length ? Math.round(completed / plan.items.length * 100) : 0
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
      storeDraft({ plan: next, previousWeeks: {} }); setCreating(false); setFeedback('')
      saveTrace('生成学习计划', { plan_id: next.id, version: next.version, node: 'human_review', tasks: next.items.length, mode: demo ? 'demo' : 'api' })
    } catch (error) { setFailure(errorText(error)) } finally { setBusy('') }
  }
  async function review(approved: boolean) {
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
        storeDraft({ plan: next, previousWeeks: Object.fromEntries(previous.items.map(item => [item.knowledge_node_id, item.week_number])) })
        setFeedback(''); setMessage(`已生成第 ${next.version} 版草稿，请核对本轮调整。`)
      }
      saveTrace(approved ? '激活学习计划' : '重排学习计划', { plan_id: next.id, version: next.version, status: next.status, node: approved ? 'END' : 'human_review', mode: demo ? 'demo' : 'api' })
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        storeDraft(null); await current.refetch(); setMessage('计划状态已更新，已重新获取当前生效计划。')
      } else setFailure(errorText(error))
    } finally { setBusy('') }
  }
  return <div className="study-page">
    <header className="page-heading study-page-heading"><div><span className="eyebrow">LEARNING PLANNER</span><h1>学习计划</h1><p>规划每周学习路线，追踪每个知识点的掌握进度。</p></div>
      {plan && !isDraft && !creating && <button type="button" className="btn" onClick={() => { setCreating(true); setMessage(''); setFailure('') }}><Plus size={16}/>制定新计划</button>}</header>
    {message && <div className="notice" role="status"><CircleCheck size={16}/>{message}</div>}
    {failure && <div className="notice study-warning" role="alert">{failure}</div>}
    {busy && <StudyFeedback key={busy} steps={busy === 'approve' ? ['正在确认计划', '正在同步计划状态'] : ['正在读取学习画像', '正在组织知识点与先修关系', '正在整理每周学习任务']}/>}
    {!demo && !draft && current.isPending ? <StudyFeedback steps={['正在加载当前计划']}/> :
      !demo && !draft && current.isError ? <div className="notice study-warning" role="alert">计划加载失败 · {errorText(current.error)}<button className="btn" onClick={() => void current.refetch()}>重试</button></div> :
      creating || !plan ? <NewPlan key={demo ? 'demo' : profile.data?.profile.weekly_hours} profile={demo ? demoProfile() : profile.data?.profile || {}} busy={Boolean(busy)}
        onSubmit={generate} onCancel={plan ? () => setCreating(false) : undefined}/> :
      <>
        <section className="panel study-plan-summary"><div className="study-summary-top"><span className="study-icon"><Map size={22}/></span><span className={`study-status ${isDraft ? 'draft' : 'completed'}`}>{isDraft ? '待你审核' : '执行中'} · V{plan.version}</span></div>
          <h2>{plan.title}</h2><p>{plan.goal_summary}</p>
          <div className="study-plan-facts"><span><CalendarDays size={15}/>{plan.target_weeks} 周</span><span><Clock3 size={15}/>每周 {plan.weekly_hours} 小时</span><span><ListChecks size={15}/>{plan.items.length} 个任务</span></div>
          {isDraft ? <div className="study-draft-note"><Flag size={15}/>Planner 已生成草稿，等待你确认或提出修改意见。</div> :
            <div className="study-plan-progress"><span>整体完成进度 <b>{completed} / {plan.items.length} 项</b></span><div className="study-meter"><i style={{width: `${completion}%`}}/></div>
            {plan.confirmed_at && <small>{new Date(plan.confirmed_at).toLocaleDateString('zh-CN')} 生效</small>}</div>}
        </section>
        {!demo && tree.isError && <div className="notice study-warning">知识点目录加载失败。<button className="btn" onClick={() => void tree.refetch()}>重新加载</button></div>}
        <Roadmap key={plan.id} plan={plan} nodes={nodes} previousWeeks={draft?.previousWeeks || {}}/>
        {isDraft && <section className="panel study-card"><div className="study-head"><div className="study-icon"><MessageSquare size={20}/></div><div><h2>审核计划</h2><p>确认后本计划会出现在学习总览中。</p></div></div>
          {plan.feedback_history.length > 0 && <details className="study-history"><summary>修改记录 · {plan.feedback_history.length} 轮</summary><ol>{plan.feedback_history.map((entry, index) => <li key={index}><b>V{entry.version}</b> {entry.feedback || '调整计划安排'}</li>)}</ol></details>}
          <label className="field">修改意见<textarea rows={2} maxLength={2000} value={feedback} onChange={event => setFeedback(event.target.value)} placeholder="希望优先练习哪些知识点？" /></label>
          <div className="study-chips">{suggestions.map(text => <button className="study-chip" type="button" key={text} onClick={() => setFeedback(text)}>{text}</button>)}</div>
          <div className="study-actions"><button className="btn" disabled={!!busy || !feedback.trim()} onClick={() => void review(false)}>重新安排</button><button className="btn primary" disabled={!!busy} onClick={() => void review(true)}><Check size={16}/>确认并激活计划</button></div>
        </section>}
      </>}
  </div>
}
