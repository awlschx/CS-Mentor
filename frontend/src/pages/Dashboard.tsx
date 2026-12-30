import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowRight, ArrowUpRight, BookOpen, BrainCircuit, CalendarDays, ChartNoAxesColumn,
  Check, ChevronRight, CircleCheck, Clock3, CodeXml, Cpu, Database, Globe2, Layers,
  Network, PencilLine, Radar, RotateCcw, Target, X, type LucideIcon,
} from 'lucide-react'
import { subjects, useSession } from '../lib'
import { useWorkspace } from '../workspace'
import { lessonLink, type StudyNode } from './planData'
import './dashboard.css'

const icons: Record<string, LucideIcon> = {
  llm_agent: Layers, database: Database, network: Globe2, os: Cpu, dsa: Network,
}
const percent = (ratio: number) => Math.round(ratio * 100)
type Workspace = ReturnType<typeof useWorkspace>

function SubjectIcon({ node }: { node: StudyNode }) {
  const Icon = icons[node.subject] ?? CodeXml
  return <span className={'topic-icon topic-' + node.subject}><Icon size={21}/></span>
}

function GettingStarted({ data }: { data: Workspace }) {
  const choices = [...new Set([...data.focusSubjects, ...Object.keys(subjects)])]
    .map(subject => data.nodes.find(node => node.subject === subject && !node.code.endsWith('.root')))
    .filter((node): node is StudyNode => !!node)
    .slice(0, 3)
  return <>
    <div className="first-plan">
      <h3>安排第一周的学习</h3>
      <p>根据学习画像生成一份草稿。你可以先调整每周的任务，再确认计划。</p>
      <Link className="btn primary" to="/planner">制定学习计划<ArrowRight size={16}/></Link>
    </div>
    {!!choices.length && <h3>也可以先从一个考点开始</h3>}
    {choices.map(node => <Link key={node.code} className="week-row topic-link" to={'/tutor?node_code=' + encodeURIComponent(node.code)}>
      <SubjectIcon node={node}/><div><strong>{node.name}</strong><div className="topic-sub">{subjects[node.subject]}</div></div>
      <ChevronRight size={16}/>
    </Link>)}
  </>
}

function Welcome({ data }: { data: Workspace }) {
  const { demo, user } = useSession()
  const { plan, week, thisWeek, nodes } = data
  const date = new Date()
  const hour = date.getHours()
  const greeting = hour < 6 ? '夜深了' : hour < 12 ? '早上好' : hour < 14 ? '中午好' : hour < 18 ? '下午好' : '晚上好'
  const task = thisWeek.find(t => t.status === 'in_progress') || thisWeek.find(t => t.status === 'pending')
    || plan?.items.find(t => t.status !== 'completed')
  const node = nodes.find(n => n.id === task?.knowledge_node_id)
  const link = (path: string) => plan && task && node ? lessonLink(path, node, task, plan) : path
  return <section className="welcome">
    <div className="welcome-copy">
      <div className="welcome-date"><CalendarDays size={15}/>
        {date.toLocaleDateString('zh-CN', {month:'long', day:'numeric'})}
        <span>{date.toLocaleDateString('zh-CN', {weekday:'long'})}</span>
      </div>
      <h1><span>{greeting}，{demo ? '小林同学' : user?.username || '同学'}</span><span className="wave" aria-hidden="true">👋</span></h1>
      <p>{plan ? <><span>{plan.title}</span><i/>第 {week} / {plan.target_weeks} 周</> :
        data.loading ? '正在读取学习计划…' : '从你的求职目标出发，安排每周的学习任务。'}</p>
      <div className="welcome-links">
        <Link className="btn primary" to={node ? link('/tutor') : '/planner'}>
          {node ? '继续学习' : plan || data.loading ? '查看计划' : '制定计划'}<ArrowRight size={17}/>
        </Link>
        <Link className="btn" to={link('/quiz')}><PencilLine size={16}/>快速练习</Link>
      </div>
    </div>
  </section>
}

function WeeklyTasks({ data }: { data: Workspace }) {
  const { plan, nodes, thisWeek, complete, week } = data
  const [filter, setFilter] = useState('all')
  const tasks = thisWeek.filter(item => filter === 'all' || (item.status === 'completed') === (filter === 'done'))
  const progress = percent(complete / (thisWeek.length || 1))
  return <section className="panel week-list">
    <div className="overview-title"><h2>本周任务</h2>{plan && <span>第 {week} 周</span>}
      {plan && <Link className="overview-more" to="/planner">查看计划<ChevronRight size={15}/></Link>}
    </div>
    {thisWeek.length > 0 && <>
      <div className="week-line">
        <span>已完成 <b>{complete}</b> / {thisWeek.length}</span>
        <div role="progressbar" aria-label="本周完成进度" aria-valuenow={progress}><i style={{ width: progress + '%' }}/></div>
        <strong>{progress}%</strong>
      </div>
      <div className="week-tabs" role="group" aria-label="筛选本周任务">
        {[['all','全部'], ['todo','待完成'], ['done','已完成']].map(([value, label]) => <button type="button"
          key={value} aria-pressed={filter === value} onClick={() => setFilter(value)}>{label}</button>)}
      </div>
    </>}
    {plan && tasks.map(item => {
      const node = nodes.find(entry => entry.id === item.knowledge_node_id)
      if (!node) return null
      const done = item.status === 'completed'
      const started = item.status === 'in_progress'
      const tutorPath = lessonLink('/tutor', node, item, plan)
      return <div className="week-row" key={item.id}>
        <Link className="topic-link" to={tutorPath}>
          <SubjectIcon node={node}/>
          <div><strong>{node.name}</strong>
            <div className="topic-sub">
              <span>{subjects[node.subject]}</span><i/><Clock3 size={13}/>{item.estimated_hours} 小时
              {started && <em>进行中</em>}
            </div>
          </div>
        </Link>
        <Link className="week-quiz" aria-label={'练习' + node.name} title="直接练习" to={lessonLink('/quiz', node, item, plan)}>
          <PencilLine size={16}/>
        </Link>
        <Link className={'week-action ' + item.status} to={tutorPath}>
          {done ? <><CircleCheck size={15}/>已完成</> : <>{started ? '继续' : '学习'}<ChevronRight size={14}/></>}
        </Link>
      </div>
    })}
    {!tasks.length && (!plan && !data.loading ? <GettingStarted data={data}/> : <div className="overview-empty">
      {data.loading ? '正在加载任务…' : <><Check size={23}/>{!thisWeek.length ? '本周没有安排任务' : filter === 'done' ? '本周还没有完成的任务' : '本周任务已全部完成'}</>}
    </div>)}
  </section>
}

function Statistics({ data }: { data: Workspace }) {
  const studied = data.stats.reduce((sum, s) => sum + s.practiced_nodes, 0)
  const total = data.stats.reduce((sum, s) => sum + s.total_nodes, 0)
  const average = data.stats.reduce((sum, s) => sum + s.avg_mastery * s.practiced_nodes, 0) / (studied || 1)
  const dialog = useRef<HTMLDialogElement>(null)
  const [list, setList] = useState<'已学考点' | '掌握度明细' | '待复习'>('已学考点')
  const records = list === '待复习' ? data.due : list === '已学考点' ? data.records :
    [...data.records].sort((a,b) => a.mastery_score - b.mastery_score)
  function show(title: typeof list) {
    setList(title)
    dialog.current?.showModal()
  }
  return <section className="panel overview-stats">
    <h2>学习数据</h2>
    <div>
      <button onClick={() => show('已学考点')}><span><BookOpen size={15}/>已学考点</span><strong>{studied}</strong><small> / {total}</small></button>
      <button onClick={() => show('掌握度明细')}><span><Target size={16}/>平均掌握度</span><strong>{studied ? percent(average) : '—'}</strong>{!!studied && <b>%</b>}</button>
      <button onClick={() => show('待复习')}><span><RotateCcw size={15}/>待复习</span><strong>{data.due.length}</strong><small> 项</small></button>
    </div>
    <dialog className="sheet score-detail" aria-label={list} ref={dialog}
      onClick={event => { if (event.target === event.currentTarget) dialog.current?.close() }}>
      <div className="sheet-caption"><h2>{list}</h2>
        <button className="icon-btn" aria-label="关闭明细" onClick={() => dialog.current?.close()}><X size={18}/></button>
      </div>
      <div className="choice-list">
        {records.map(r => {
          const node = data.nodes.find(n => n.id === r.knowledge_node_id)
          return node && <Link key={node.id} to={(list === '已学考点' ? '/tutor' : '/quiz') + '?node_code=' + encodeURIComponent(node.code)}>
            <SubjectIcon node={node}/><span>{node.name}<small>{subjects[node.subject]}</small></span>
            <b>{percent(r.mastery_score)}%</b><ChevronRight size={15}/>
          </Link>
        })}
        {!records.length && <p className="muted">{list === '待复习' ? '当前没有到期的复习任务。' : '完成第一次练习后，这里会显示每个考点的掌握度。'}</p>}
      </div>
    </dialog>
  </section>
}

const axes = [
  ['llm_agent', 'LLM & Agent'], ['database', '数据库'], ['network', '计算机网络'],
  ['os', '操作系统'], ['dsa', '数据结构'],
]
const center = { x: 180, y: 137 }
function point(index: number, level: number) {
  const angle = index * 2 * Math.PI / axes.length
  const radius = 95 * level
  return { x: center.x + Math.sin(angle) * radius, y: center.y - Math.cos(angle) * radius }
}
function polygon(levels: number[]) {
  return levels.map((value, i) => {
    const { x, y } = point(i, value)
    return x + ',' + y
  }).join(' ')
}

function Mastery({ data }: { data: Workspace }) {
  const [mode, setChart] = useState<'radar' | 'bar'>()
  const chart = mode ?? (data.stats.filter(stat => stat.practiced_nodes).length < 3 ? 'bar' : 'radar')
  const points = axes.map(([subject, name]) => {
    const stat = data.stats.find(item => item.subject === subject)
    const value = stat?.avg_mastery || 0
    return { name, value, subject, label: stat?.practiced_nodes ? percent(value) + '%' : '未练习' }
  })
  return <section className="panel mastery">
    <div className="overview-title"><h2>学科掌握度</h2>
      <div className="chart-select" role="group" aria-label="图表类型">
        <button aria-pressed={chart === 'radar'} onClick={() => setChart('radar')} title="雷达图" aria-label="雷达图"><Radar size={16}/></button>
        <button aria-pressed={chart === 'bar'} onClick={() => setChart('bar')} title="条形图" aria-label="条形图"><ChartNoAxesColumn size={16}/></button>
      </div>
    </div>
    <div className="mastery-plot">
      {chart === 'radar' ? <svg viewBox="0 0 360 268" role="img" aria-label={points.map(p => p.name + ' ' + p.label).join('，')}>
        {[1, .8, .6, .4, .2].map((level, i) => <polygon key={level} points={polygon(points.map(() => level))}
          fill={i % 2 === 0 ? 'var(--soft)' : 'var(--panel)'} stroke="var(--chart-line)" strokeLinejoin="round"/>)}
        {points.map((p, i) => {
          const {x, y} = point(i, 1)
          return <line key={p.name} x1={center.x} y1={center.y} x2={x} y2={y} stroke="var(--chart-line)"/>
        })}
        <polygon points={polygon(points.map(p => p.value))} fill="var(--chart-fill)" fillOpacity=".27" stroke="var(--chart-stroke)" strokeWidth="2.3"/>
        {points.map((p, i) => {
          const dot = point(i, p.value)
          const { x, y } = point(i, 1)
          const dx = [0, 42, 22, -22, -44][i]
          const dy = [-26, -3, 22, 22, -3][i]
          return <g key={p.subject}>
            <circle cx={dot.x} cy={dot.y} r="4.3" fill="var(--chart-stroke)" stroke="var(--panel)" strokeWidth="1.8"/>
            <text x={x + dx} y={y + dy} textAnchor="middle" fontSize="13" fill="var(--muted)">{p.name}</text>
            <text x={x + dx} y={y + dy + 18} textAnchor="middle" fontWeight="650" fontSize="13.5" fill="var(--text)">{p.label}</text>
          </g>
        })}
      </svg> : <div className="chart-bars">
        {points.map(p => <div key={p.subject}><span>{p.name}</span><div><i style={{width: percent(p.value) + '%'}}/></div><b>{p.label}</b></div>)}
      </div>}
    </div>
  </section>
}

function ReviewPanel({ data }: { data: Workspace }) {
  const [all, setAll] = useState(false)
  const records = all ? data.records.filter(r => r.common_misconceptions.length > 0) : data.due
  return <section className="panel reviews" id="reviews">
    <div className="overview-title"><h2>{all ? '历史易错点' : '复习清单'}</h2>
      <button className="overview-more" onClick={() => setAll(!all)}>{all ? '返回待复习' : '历史易错点'}<ChevronRight size={15}/></button>
    </div>
    <div className="review-grid">
      {records.map(r => {
        const node = data.nodes.find(n => n.id === r.knowledge_node_id)
        return node && <Link key={node.id} to={'/quiz?node_code=' + encodeURIComponent(node.code)}>
          <span><BrainCircuit size={16}/>{subjects[node.subject]}<ArrowUpRight size={16}/></span>
          <strong>{node.name}</strong>
          {r.common_misconceptions.map(text => <p key={text}>{text}</p>)}
        </Link>
      })}
    </div>
    {!records.length && <p className="muted">{all ? '练习时遇到的易错点会记录在这里。' : '当前没有到期的复习任务。'}</p>}
  </section>
}

export default function Dashboard() {
  const data = useWorkspace()
  const shortWeek = !!data.plan && data.thisWeek.length < 4
  return <div className="overview">
    {data.error && <div className="overview-error" role="alert">部分学习数据加载失败。<button onClick={data.retry}>重新加载</button></div>}
    <Welcome data={data}/>
    <div className={'overview-grid' + (shortWeek ? ' short-week' : '')}>
      <WeeklyTasks data={data}/>
      <div className="overview-charts"><Statistics data={data}/><Mastery data={data}/></div>
      {shortWeek && <ReviewPanel data={data}/>}
    </div>
    {!shortWeek && <ReviewPanel data={data}/>}
  </div>
}
