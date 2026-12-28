import { useId, useState, type CSSProperties } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowRight, ArrowUpRight, BookOpen, BrainCircuit, CalendarDays, Check, ChevronRight, CircleCheck,
  Clock3, Code2, Crosshair, Database, Flag, GitFork, Globe2, Hourglass, Layers3, ListChecks,
  Monitor, Network, NotebookPen, PanelsTopLeft, RotateCcw, Route, ScanLine, Target, type LucideIcon,
} from 'lucide-react'
import { Bar, BarChart, Cell, PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { subjects, type MasteryRecord } from '../lib'
import { useWorkspace } from '../workspace'
import { lessonLink, type StudyNode } from './planData'

const subjectStyle: Record<string, { icon: LucideIcon; color: string; name: string }> = {
  llm_agent: { icon: GitFork, color: 'violet', name: 'LLM & Agent' },
  database: { icon: Database, color: 'blue', name: '数据库' },
  network: { icon: Globe2, color: 'green', name: '计算机网络' },
  os: { icon: Monitor, color: 'amber', name: '操作系统' },
  dsa: { icon: Network, color: 'pink', name: '数据结构' },
}
const names: Record<string, string> = {
  'llm_agent.rag.hybrid_search': 'Agentic RAG 混合检索与重排',
  'database.tx.mvcc_locks': '事务隔离级别与 MVCC',
  'network.tcp.handshake_wave': 'TCP 三次握手与四次挥手',
}
const percent = (value: number) => Math.round(100 * value)
type Workspace = ReturnType<typeof useWorkspace>

function Hero({ data }: { data: Workspace }) {
  const { plan, week, nodes, thisWeek } = data
  const task = thisWeek.find(item => item.status !== 'completed') || plan?.items.find(item => item.status !== 'completed')
  const node = nodes.find(node => node.id === task?.knowledge_node_id)
  const resume = task && node && plan ? lessonLink('/tutor', node, task, plan) : '/planner'
  return <section className="study-hero">
    <div className="hero-grid" aria-hidden="true" />
    <img className="hero-art" src="/learning-stack.jpg" alt="" />
    <div className="hero-content">
      <div className="hero-kicker"><span className="hero-label"><Route size={13} />学习路线</span><span className="hero-state"><i />{plan ? '执行中' : '待规划'}</span></div>
      <h2>{plan?.title || (data.loading ? '正在读取学习计划' : '制定你的学习计划')}</h2>
      <div className="hero-meta">{plan ? <><span><CalendarDays />第 {week} 周 / 共 {plan.target_weeks} 周</span><i/><span><Clock3 />每周 {plan.weekly_hours} 小时</span></> : <span>从目标岗位和每周可投入的时间开始。</span>}</div>
      <div className="hero-actions"><Link className="hero-primary" to={resume}>{plan && task ? '继续学习' : '进入学习计划'}<ArrowRight size={16}/></Link>{plan && <Link className="hero-secondary" to="/planner">查看计划<ChevronRight size={15}/></Link>}</div>
    </div>
  </section>
}

function Metric({ title, icon: Icon, value, unit, note, color, graphic }: {
  title: string; icon: LucideIcon; value: number | string; unit?: string; note: string; color: string; graphic: React.ReactNode
}) {
  return <div className={'metric panel tone-' + color}><div className="metric-label"><span className="metric-icon"><Icon size={16}/></span>{title}</div>
    <div className="metric-main"><strong>{value}<small>{unit}</small></strong><div className="metric-art" aria-hidden="true">{graphic}</div></div>
    <div className="metric-note">{note}</div></div>
}

function Metrics({ data }: { data: Workspace }) {
  const { stats, complete, thisWeek, due } = data
  const count = stats.reduce((n, stat) => n + stat.practiced_nodes, 0)
  const total = stats.reduce((n, stat) => n + stat.total_nodes, 0)
  const avg = stats.reduce((n, stat) => n + stat.avg_mastery * stat.practiced_nodes, 0) / (count || 1)
  const rate = thisWeek.length ? complete / thisWeek.length : 0
  const bars = Object.keys(subjects).map(key => stats.find(stat => stat.subject === key)?.avg_mastery || 0)
  return <section className="metrics" aria-label="学习指标">
    <Metric title="已点亮知识点" icon={Layers3} value={count} unit={' / ' + total} note="已练习 / 全部知识点" color="violet" graphic={<div className="mini-dots">{Array.from({ length: 18 }, (_, i) => <i key={i} className={i < 18 * count / (total || 1) ? 'on' : ''}/>)}</div>} />
    <Metric title="平均掌握度" icon={Crosshair} value={percent(avg)} unit="%" note="已练习知识点的平均水平" color="green" graphic={<div className="mini-bars">{bars.map((score,i) => <i key={i} style={{height: (6 + score * 24) + 'px', opacity: 0.4 + i * 0.14}}/>)}</div>} />
    <Metric title="本周计划完成率" icon={ListChecks} value={percent(rate)} unit="%" note={`本周已完成 ${complete} / ${thisWeek.length} 项任务`} color="blue" graphic={<div className="mini-ring" style={{'--angle': percent(rate) + '%'} as CSSProperties}><Check size={13}/></div>} />
    <Metric title="待复习考点" icon={RotateCcw} value={due.length} unit=" 项" note="已到复习时间的知识点" color="amber" graphic={<div className="folio"><i/><i/><i><Clock3 size={14}/></i></div>} />
  </section>
}

function TaskPanel({ data }: { data: Workspace }) {
  const [tab, setTab] = useState('todo')
  const { plan, nodes, thisWeek, complete } = data
  const tasks = thisWeek.filter(item => tab === 'done' ? item.status === 'completed' : item.status !== 'completed')
  return <section className="panel dashboard-tasks">
    <div className="panel-title"><h2><span className="section-icon"><ListChecks size={19}/></span>本周学习任务</h2><Link className="subtle-link" to="/planner">全部计划<ArrowUpRight size={14}/></Link></div>
    <div className="task-tabs" aria-label="筛选计划项">{[['todo','待完成',thisWeek.length-complete],['done','已完成',complete]].map(([key,label,n]) =>
      <button key={key} aria-pressed={tab === key} className={tab === key ? 'active' : ''} onClick={() => setTab(String(key))}>{label}<span>{n}</span></button>)}</div>
    <div className="task-list">
      {tasks.map(item => {
        const node = nodes.find(node => node.id === item.knowledge_node_id)
        if (!node || !plan) return null
        const style = subjectStyle[node.subject] || { icon: Code2, name: node.subject, color: 'violet' }
        const Icon = style.icon
        return <div key={item.id} className="dash-task">
          <Link className={'subject-icon tone-' + style.color} to={lessonLink('/tutor', node, item, plan)} aria-label={'学习' + node.name}><Icon size={21}/></Link>
          <div className="task-info"><Link to={lessonLink('/tutor', node, item, plan)}>{names[node.code] || node.name}</Link>
            <div className="task-meta"><span>{style.name}</span><i/><span><Clock3 size={11} />{item.estimated_hours} 小时</span><span className={'task-status ' + item.status}><b/>{item.status === 'in_progress' ? '进行中' : item.status === 'completed' ? '已完成' : '待学习'}</span></div></div>
          <Link className="task-quiz" title="直接测验" aria-label={'直接测验 · ' + node.name} to={lessonLink('/quiz', node, item, plan)}><NotebookPen size={15}/></Link>
          <Link className="task-open" title="进入精讲" aria-label={'进入精讲 · ' + node.name} to={lessonLink('/tutor', node, item, plan)}><ChevronRight size={16}/></Link>
        </div>
      })}
      {!tasks.length && <div className="dash-empty"><CircleCheck size={25}/><span>{tab === 'done' ? '本周还没有已完成任务' : plan ? '本周任务已全部完成' : '还没有生效的学习计划'}</span>{!plan && <Link to="/planner">制定计划</Link>}</div>}
    </div>
  </section>
}

function MasteryChart({ data }: { data: Workspace }) {
  const [mode, setMode] = useState('radar')
  const gradient = useId().replace(/:/g, '')
  const points = ['llm_agent','database','os','network','dsa'].map(subject => ({
    name: subjectStyle[subject].name, value: percent(data.stats.find(s => s.subject === subject)?.avg_mastery || 0),
  }))
  return <section className="panel mastery-panel">
    <div className="panel-title"><h2><span className="section-icon"><ScanLine size={18}/></span>学科掌握度</h2>
      <button className="chart-mode" onClick={() => setMode(mode === 'radar' ? 'bar' : 'radar')} title="切换图表">{mode === 'radar' ? '雷达图' : '条形图'}<PanelsTopLeft size={12}/></button></div>
    <div className="chart-area" aria-label={points.map(p => p.name + ' ' + p.value + '%').join('，')}>
      <ResponsiveContainer width="100%" height="100%" minWidth={0}>
        {mode === 'radar' ? <RadarChart data={points} outerRadius="67%" margin={{ left: 10, right: 10, top: 4, bottom: 0 }}>
          <defs><linearGradient id={gradient} x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stopColor="#7261f3" stopOpacity={0.4}/><stop offset="100%" stopColor="#a796ff" stopOpacity={0.18}/></linearGradient></defs>
          <PolarGrid stroke="var(--chart-grid)" radialLines gridType="polygon" />
          <PolarAngleAxis dataKey="name" tick={{ fill: 'var(--muted)', fontSize: 11 }}/>
          <PolarRadiusAxis domain={[0,100]} tickCount={6} tick={false} axisLine={false}/>
          <Radar name="掌握度" dataKey="value" stroke="#7362df" strokeWidth={2} fill={'url(#' + gradient + ')'} dot={{ r: 3, fill: '#7865e5', stroke: 'var(--panel)', strokeWidth: 1.4 }}/>
          <Tooltip formatter={v => String(v) + '%'} contentStyle={{ background: 'var(--panel)', borderColor: 'var(--border)', borderRadius: 10 }}/>
        </RadarChart> : <BarChart data={points} layout="vertical" margin={{top:12,bottom:6,left:2,right:20}}>
          <XAxis type="number" domain={[0,100]} hide/><YAxis type="category" dataKey="name" width={78} tick={{fill:'var(--muted)',fontSize:11}} axisLine={false} tickLine={false}/>
          <Tooltip formatter={v => String(v) + '%'} contentStyle={{background:'var(--panel)',borderColor:'var(--border)'}}/><Bar dataKey="value" name="掌握度" radius={[0,4,4,0]} barSize={11}>{points.map(p => <Cell key={p.name} fill="#8775ef"/>)}</Bar>
        </BarChart>}
      </ResponsiveContainer>
    </div>
    <div className="radar-key"><i/>当前掌握度 <span>·</span> 五大学科</div>
  </section>
}

function ReviewList({ records, nodes }: { records: MasteryRecord[]; nodes: StudyNode[] }) {
  const entries = records.flatMap(r => r.common_misconceptions.map(text => ({text, node: nodes.find(n => n.id === r.knowledge_node_id)})))
  return <section className="panel review-panel"><div className="panel-title"><h2><span className="section-icon amber-icon"><BrainCircuit size={19}/></span>历史概念误区</h2></div>
    {entries.length ? <div className="review-list">{entries.map(({text,node}) => <Link key={node?.code + text} to={'/quiz?node_code=' + encodeURIComponent(node?.code || '')}><span>{subjects[node?.subject || '']}</span><strong>{text}</strong><ArrowUpRight size={15}/></Link>)}</div> : <p className="muted">作答诊断记录的概念误区会显示在这里。</p>}
  </section>
}
export default function Dashboard() {
  const data = useWorkspace()
  const today = new Date()
  return <div className="dashboard">
    <div className="dash-heading"><div><h1>学习总览</h1><p>你的个人学习进度与本周安排</p></div><span className="dash-date"><CalendarDays size={15}/>{new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(today)}</span></div>
    {data.error && <div className="notice" role="alert">部分学习数据加载失败。<button className="subtle-link" onClick={() => void data.retry()}>重新加载</button></div>}
    <Hero data={data}/><Metrics data={data}/>
    <div className="dash-pair"><TaskPanel data={data}/><MasteryChart data={data}/></div>
    <ReviewList records={data.records} nodes={data.nodes}/>
  </div>
}
