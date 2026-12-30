import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { Background, Controls, MarkerType, Position, ReactFlow } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  ArrowRight, ArrowUp, ArrowUpRight, BookOpen, BrainCircuit, Check, ChevronDown, Code2, Copy,
  Database, Globe, Layers3, ListTree, LoaderCircle, MessagesSquare, Monitor, Network, NotebookPen,
  Search, Square, SquarePen, Waypoints, X, type LucideIcon,
} from 'lucide-react'
import { api, saveTrace, subjects, useDemoProgress, useSession, type MasteryRecord } from '../lib'
import { Evidence, RichText, showCitation } from './KnowledgeParts'
import { flatTopics, problem, useTopicTree, type Retrieval, type Topic } from './knowledge-data'
import { askTutor } from './knowledge-stream'
import './tutor-library.css'

const subjectIcons: Record<string, LucideIcon> = {
  database: Database, network: Globe, dsa: Code2, os: Monitor, llm_agent: BrainCircuit,
}
const levels = { unknown: '未练习', weak: '薄弱', learning: '巩固中', learned: '已掌握' }
function grade(value?: number) {
  if (value == null) return 'unknown'
  if (value < 0.4) return 'weak'
  return value < 0.8 ? 'learning' : 'learned'
}

interface NavigatorProps {
  topics: Topic[]
  selected?: Topic
  scores: Record<string, number>
  choose: (topic?: Topic) => void
}

function TopicGraph({ topics, selected, scores, choose }: NavigatorProps) {
  const focus = selected ?? topics.find(t => t.prerequisites.length) ?? topics[0]
  const rows = [
    topics.filter(t => focus.prerequisites.includes(t.code)),
    [focus],
    topics.filter(t => t.prerequisites.includes(focus.code)),
  ].filter(row => row.length)
  const nodes = rows.flatMap((row, y) => row.map((topic, x) => ({
    id: topic.code, data: { label: topic.name },
    position: { x: (x - (row.length - 1) / 2) * 190, y: y * 130 },
    sourcePosition: Position.Bottom, targetPosition: Position.Top,
    className: 'kb-flow-node ' + grade(scores[topic.code]) + (topic === selected ? ' active' : ''),
  })))
  const visible = new Set(nodes.map(n => n.id))
  const edges = rows.flat().flatMap(t => t.prerequisites.filter(code => visible.has(code)).map(code => ({
    id: code + '--' + t.code, source: code, target: t.code,
    markerEnd: { type: MarkerType.ArrowClosed, color: '#819b97' },
    style: { stroke: '#819b97', strokeWidth: 1.5 },
  })))
  return <>
    <select aria-label="查看知识点关系" value={focus.code} onChange={e => choose(topics.find(t => t.code === e.target.value))}>
      {topics.map(t => <option key={t.code} value={t.code}>{t.name}</option>)}
    </select>
    <div className="kb-flow">
      <ReactFlow key={focus.code} nodes={nodes} edges={edges} nodesDraggable={false} nodesConnectable={false}
        fitView fitViewOptions={{ padding: 0.1, maxZoom: 1.05 }} minZoom={0.2}
        onNodeClick={(_, n) => choose(topics.find(t => t.code === n.id))}>
        <Background color="#92b0a8" gap={17} size={1} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
    <p className="kb-graph-note">{edges.length ? '从前置知识点指向进阶知识点，点击节点提问。' : '这个知识点暂时没有依赖关系。'}</p>
  </>
}

function Directory({ roots, loading, error, retry, ...props }: NavigatorProps & {
  roots: Topic[]; loading: boolean; error: Error | null; retry: () => void
}) {
  const { selected, scores, choose, topics } = props
  const [graph, setGraph] = useState(false)
  const [filter, setFilter] = useState('')
  const [closed, setClosed] = useState<Record<string, boolean>>({})
  const current = useRef<HTMLButtonElement>(null)
  const term = filter.trim().toLowerCase()
  useEffect(() => {
    setFilter('')
    setClosed({})
    const frame = requestAnimationFrame(() => current.current?.scrollIntoView({ block: 'nearest' }))
    return () => cancelAnimationFrame(frame)
  }, [selected?.code, graph])

  function branch(topic: Topic, depth: number, includeAll = false): ReactNode {
    const match = includeAll || [topic.name, subjects[topic.subject], ...topic.key_concepts].join(' ').toLowerCase().includes(term)
    const children = topic.children.map(t => branch(t, depth + 1, match))
    if (!match && !children.some(Boolean)) return null
    const root = depth === 0
    const folded = !term && (closed[topic.code] ?? (root && topic.subject !== (selected ?? topics[0])?.subject))
    const Icon = subjectIcons[topic.subject] || BookOpen
    const name = root ? subjects[topic.subject] ?? topic.name : topic.name
    const score = scores[topic.code]
    const level = grade(score)
    return <div key={topic.code} className={root ? 'kb-subject' : 'kb-branch'}>
      <div className={'kb-tree-row' + (selected === topic ? ' selected' : '')}>
        <button ref={selected === topic ? current : null} aria-current={selected === topic ? 'true' : undefined}
          onClick={() => choose(topic)} title={score == null ? name : name + ' · 掌握度 ' + Math.round(score * 100) + '%'}>
          {root ? <Icon size={17} /> : <i className={'kb-grade ' + level} aria-label={levels[level]} />}
          <span>{name}</span>
        </button>
        {!!topic.children.length && !term && <button aria-expanded={!folded}
          aria-label={(folded ? '展开' : '折叠') + name}
          onClick={() => setClosed(prev => ({ ...prev, [topic.code]: !folded }))}>
          <ChevronDown size={15} />
        </button>}
      </div>
      {!folded && children}
    </div>
  }

  const branches = roots.map(t => branch(t, 0))
  return <div className="kb-navigation">
    <div className="kb-switch">
      <button aria-pressed={!graph} onClick={() => setGraph(false)}><ListTree size={16} />知识目录</button>
      <button aria-pressed={graph} onClick={() => setGraph(true)}><Network size={16} />依赖图谱</button>
    </div>
    {loading ? <div className="kb-empty" role="status">正在加载知识目录…</div>
      : error ? <div className="kb-empty" role="alert">{problem(error)}<button className="btn" onClick={retry}>重新加载</button></div>
        : !topics.length ? <div className="kb-empty"><BookOpen />暂时没有知识点<Link className="btn" to="/library">导入种子库</Link></div>
          : graph ? <TopicGraph {...props} /> : <>
            <label className="kb-search"><Search size={15} />
              <input type="search" placeholder="搜索知识点或概念" aria-label="搜索知识点" value={filter} onChange={e => setFilter(e.target.value)} />
            </label>
            <div className="kb-tree">
              {!term && <button className="kb-all" aria-current={!selected ? 'true' : undefined} onClick={() => choose()}>
                <MessagesSquare size={17} />自由提问
              </button>}
              {branches.some(Boolean) ? branches : <div className="kb-empty">没有匹配的知识点<button className="btn" onClick={() => setFilter('')}>清除搜索</button></div>}
            </div>
          </>}
    <div className="kb-legend">{Object.entries(levels).map(([level, label]) =>
      <span key={level}><i className={'kb-grade ' + level} />{label}</span>)}</div>
  </div>
}

const examples = [
  '为什么 RAG 要同时用向量检索和关键词检索？',
  'MySQL 如何用 MVCC 实现快照读？',
  'TCP 建立连接为什么需要三次握手？',
]
function Welcome({ topic, fill }: { topic?: Topic; fill: (value: string) => void }) {
  const concepts = topic?.key_concepts ?? []
  const prompts = topic ? [
    '请举例解释 ' + (concepts[0] || topic.name) + ' 的工作原理。',
    concepts[1] ? concepts[0] + ' 和 ' + concepts[1] + ' 有什么联系？' : '如何在面试中讲清 ' + topic.name + '？',
  ] : examples
  return <div className="kb-welcome">
    <img src="/mentor.svg" alt="" />
    <h2>{topic?.name || '今天想弄懂什么？'}</h2>
    <p>{topic?.description || '问一个计算机专业问题，或从目录中选择知识点。'}</p>
    {concepts.length > 0 && <div className="kb-concepts">{concepts.map(concept =>
      <button key={concept} onClick={() => fill('请举例解释 ' + concept + '。')}>{concept}</button>
    )}</div>}
    <div className="kb-suggestions">{prompts.map((prompt, i) => {
      const Icon = topic ? (i ? Waypoints : BookOpen) : [Layers3, Database, Globe][i]
      return <button key={prompt} onClick={() => fill(prompt)}><Icon size={17} /><span>{prompt}</span><ArrowUpRight size={15} /></button>
    })}</div>
  </div>
}

interface Turn {
  id: string
  question: string
  text: string
  retrieval?: Retrieval
  status: 'asking' | 'done' | 'stopped' | 'error'
  error?: string
}

function Answer({ turn, demo, edit, quizLink }: {
  turn: Turn; demo: boolean; edit: (text: string) => void; quizLink: string
}) {
  const [copy, setCopy] = useState<'ok' | 'error' | null>(null)
  useEffect(() => {
    if (copy) {
      const timer = window.setTimeout(() => setCopy(null), 2000)
      return () => window.clearTimeout(timer)
    }
  }, [copy])
  async function copyAnswer() {
    try { await navigator.clipboard.writeText(turn.text); setCopy('ok') }
    catch { setCopy('error') }
  }
  return <article className="kb-turn">
    <p className="kb-question">{turn.question}</p>
    <div className="kb-speaker"><img src="/mentor.svg" alt="" /><strong>CS-Mentor</strong>{demo && <small>本地演示</small>}</div>
    {turn.retrieval && <Evidence prefix={turn.id} result={turn.retrieval} />}
    {turn.text && <RichText text={turn.text} cite={i => showCitation(turn.id, i)} />}
    {turn.status === 'asking' && <div className="kb-thinking" role="status">
      <LoaderCircle size={15} className="kb-spin" />{turn.retrieval ? '正在整理讲解…' : '正在检索知识库…'}
    </div>}
    {(turn.status === 'stopped' || turn.status === 'error') && <div className="kb-warning" role="alert">
      <span>{turn.error || '已停止生成'}</span>
      <button type="button" onClick={() => edit(turn.question)}>重新编辑</button>
    </div>}
    {turn.status === 'done' && <div className="kb-turn-end">
      <button aria-live="polite" onClick={copyAnswer}>
        {copy === 'ok' ? <Check size={15} /> : <Copy size={15} />}
        {copy === 'ok' ? '已复制' : copy === 'error' ? '请选中文本复制' : '复制回答'}
      </button>
      <Link to={quizLink}>练一题 <ArrowRight size={14} /></Link>
    </div>}
  </article>
}

interface Thread { draft: string; turns: Turn[] }
function Conversation({ topic, demo, initial, quizLink, missing, openNavigation, threads }: {
  topic?: Topic; demo: boolean; initial: string; quizLink: string; missing: boolean
  openNavigation: () => void; threads: Map<string, Thread>
}) {
  const key = missing ? 'missing' : topic?.code ?? ''
  const [draft, setDraft] = useState(() => initial || threads.get(key)?.draft || '')
  const [turns, setTurns] = useState<Turn[]>(() => threads.get(key)?.turns ?? [])
  const controller = useRef<AbortController | null>(null)
  const editor = useRef<HTMLTextAreaElement>(null)
  const history = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const running = turns.at(-1)?.status === 'asking'

  // Retain each topic only while the user is in the tutor. Switching stops any current stream.
  useEffect(() => () => { controller.current?.abort(); controller.current = null }, [])
  useEffect(() => {
    threads.set(key, {
      draft, turns: running ? turns.map(t => t.status === 'asking' ? { ...t, status: 'stopped' } : t) : turns,
    })
  }, [threads, key, turns, running, draft])
  useEffect(() => {
    if (turns.length && history.current && follow.current) history.current.scrollTop = history.current.scrollHeight
  }, [turns])
  function fill(text: string) {
    setDraft(text)
    editor.current?.focus()
  }

  async function send(e?: FormEvent) {
    e?.preventDefault()
    const question = draft.trim()
    if (question.length < 2 || question.length > 1500 || controller.current || missing) return
    const id = 'turn-' + turns.length
    const ctl = new AbortController()
    controller.current = ctl
    setDraft('')
    follow.current = true
    setTurns(prev => [...prev, { id, question, text: '', status: 'asking' }])
    const update = (fn: (turn: Turn) => Turn) => {
      if (controller.current === ctl) setTurns(prev => prev.map(t => t.id === id ? fn(t) : t))
    }
    try {
      await askTutor(question, topic, demo, ctl.signal, {
        onRetrieval: result => {
          update(t => ({ ...t, retrieval: result }))
          saveTrace('答疑检索', result.debug)
        },
        onText: text => update(t => ({ ...t, text: t.text + text })),
      })
      update(t => ({ ...t, status: 'done' }))
    } catch (cause) {
      update(t => ctl.signal.aborted ? { ...t, status: 'stopped' } : { ...t, status: 'error', error: problem(cause) })
    } finally {
      if (controller.current === ctl) controller.current = null
    }
  }

  return <section className="kb-chat">
    <header className="kb-chat-head">
      <button type="button" className="icon-btn kb-browse" aria-label="打开知识目录与图谱" onClick={openNavigation}><ListTree size={19} /></button>
      <h1>AI 答疑</h1>
      {topic && <span title={topic.name}>{turns.length ? topic.name : subjects[topic.subject] ?? topic.subject}</span>}
      <div className="kb-chat-actions">
        {!!turns.length && <button className="icon-btn" title="新对话" aria-label="新对话" disabled={running}
          onClick={() => { setTurns([]); fill('') }}><SquarePen size={17} /></button>}
        {topic && <Link to={quizLink}><NotebookPen size={15} />去练习</Link>}
      </div>
    </header>
    <div className="kb-history" ref={history} onScroll={e => {
      const el = e.currentTarget
      follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 55
    }}>
      {missing ? <div className="kb-empty" role="alert">找不到对应的知识点，请从目录中重新选择。<Link to="/tutor" className="btn">自由提问</Link></div>
        : turns.length ? <div className="kb-answers">
          {turns.map(turn => <Answer key={turn.id} turn={turn} demo={demo} edit={fill} quizLink={quizLink} />)}
        </div> : <Welcome topic={topic} fill={fill} />}
    </div>
    <form className="kb-composer" onSubmit={send}>
      <textarea aria-label="向导师提问" ref={editor} placeholder="输入你的问题…" value={draft}
        disabled={missing} onChange={e => setDraft(e.target.value)} maxLength={1500} rows={2}
        onKeyDown={e => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229) {
            e.preventDefault()
            void send()
          }
        }} />
      <div>
        <Link to="/library"><BookOpen size={15} />知识库</Link>
        <small>{draft.length > 1300 ? draft.length + ' / 1500' : 'Shift + Enter 换行'}</small>
        {running
          ? <button type="button" className="kb-send" aria-label="停止生成" title="停止生成" onClick={() => controller.current?.abort()}><Square size={13} fill="currentColor" /></button>
          : <button className="kb-send" aria-label="发送提问" title="发送提问" disabled={draft.trim().length < 2 || missing}><ArrowUp size={20} /></button>}
      </div>
    </form>
  </section>
}

export default function Tutor() {
  const { demo } = useSession()
  const { mastery } = useDemoProgress()
  const [params, setParams] = useSearchParams()
  const tree = useTopicTree(demo)
  const ledger = useQuery({
    queryKey: ['mastery'], enabled: !demo,
    queryFn: () => api<MasteryRecord[]>('/profile/mastery'),
  })
  const topics = flatTopics(tree.data?.tree ?? [])
  const code = params.get('node_code')
  const topic = topics.find(t => t.code === code)
  const question = params.get('question')?.slice(0, 1500) || ''
  const [threads] = useState(() => new Map<string, Thread>())
  const dialog = useRef<HTMLDialogElement>(null)
  const [compact, setCompact] = useState(() => window.matchMedia('(max-width: 1030px)').matches)
  useEffect(() => {
    const media = window.matchMedia('(max-width: 1030px)')
    const update = () => setCompact(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])
  function choose(t?: Topic) {
    dialog.current?.close()
    if (code !== (t?.code ?? null)) setParams(t ? { node_code: t.code } : {})
  }
  const quizParams = new URLSearchParams(params)
  quizParams.delete('question')
  const codeById = new Map(topics.map(t => [t.id, t.code]))
  const scores: Record<string, number> = demo ? mastery : Object.fromEntries((ledger.data ?? [])
    .filter(row => row.confidence > 0 && codeById.has(row.knowledge_node_id))
    .map(row => [codeById.get(row.knowledge_node_id)!, row.mastery_score]))
  const directory = <Directory topics={topics} roots={tree.data?.tree ?? []} selected={topic}
    choose={choose} scores={scores} loading={tree.isLoading} error={tree.error} retry={() => tree.refetch()} />

  return <div className="kb-studio panel">
    {compact ? <dialog ref={dialog} className="kb-drawer" aria-label="知识导航"
      onClick={e => { if (e.target === e.currentTarget) dialog.current?.close() }}>
      <header>知识导航<button className="icon-btn" aria-label="关闭知识导航" onClick={() => dialog.current?.close()}><X size={18} /></button></header>
      {directory}
    </dialog> : <aside aria-label="知识导航">{directory}</aside>}
    {tree.isLoading && code ? <section className="kb-empty" role="status">正在载入知识点…</section>
      : <Conversation key={JSON.stringify([code, question, demo])} topic={topic} demo={demo} initial={question}
        threads={threads} quizLink={quizParams.size ? '/quiz?' + quizParams : '/quiz'} missing={!!code && !topic}
        openNavigation={() => {
          dialog.current?.showModal()
          dialog.current?.querySelector('.kb-tree-row.selected')?.scrollIntoView({ block: 'nearest' })
        }} />}
  </div>
}
