import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { Background, Controls, MarkerType, Position, ReactFlow } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { ArrowRight, ArrowUp, BookMarked, BookOpen, Bot, Check, ChevronDown, CircleDot, GitFork, ListTree, LoaderCircle, MessageCircle, Network, Search, Square, Waypoints } from 'lucide-react'
import { api, saveTrace, subjects, useDemoProgress, useSession } from '../lib'
import { Evidence, RichText, showCitation } from './KnowledgeParts'
import { flatTopics, problem, useTopicTree, type Retrieval, type Topic } from './knowledge-data'
import { askTutor } from './knowledge-stream'
import './tutor-library.css'

function masteryGrade(value?: number) {
  if (value == null) return 'unknown'
  if (value < 0.4) return 'weak'
  return value < 0.8 ? 'learning' : 'learned'
}
function TopicGraph({ topics, selected, choose, mastery }: {
  topics: Topic[]; selected: Topic; choose: (t: Topic) => void; mastery: Record<string, number>
}) {
  const rows = [topics.filter(t => selected.prerequisites.includes(t.code)), [selected], topics.filter(t => t.prerequisites.includes(selected.code))].filter(row => row.length)
  const nodes = rows.flatMap((row, y) => row.map((topic, x) => ({
    id: topic.code, data: { label: topic.name }, position: { x: (x - (row.length - 1) / 2) * 176, y: y * 117 },
    sourcePosition: Position.Bottom, targetPosition: Position.Top, className: 'kb-flow-node ' + masteryGrade(mastery[topic.code]) + (topic.code === selected.code ? ' active' : ''),
  })))
  const visible = new Set(nodes.map(n => n.id))
  const edges = rows.flat().flatMap(t => t.prerequisites.filter(code => visible.has(code)).map(code => ({
    id: code + '--' + t.code, source: code, target: t.code, markerEnd: { type: MarkerType.ArrowClosed, color: '#959db7' }, style: { stroke: '#959db7' },
  })))
  return <>
    <select className="kb-select" aria-label="查看知识点关系" value={selected.code} onChange={e => choose(topics.find(t => t.code === e.target.value)!)}>{topics.map(t => <option key={t.code} value={t.code}>{t.name}</option>)}</select>
    <div className="kb-flow"><ReactFlow key={selected.code} nodes={nodes} edges={edges} nodesDraggable={false} nodesConnectable={false}
      fitView fitViewOptions={{ padding: 0.17, maxZoom: 1.05 }} minZoom={0.2}
      onNodeClick={(_, n) => choose(topics.find(t => t.code === n.id)!)} proOptions={{ hideAttribution: true }}>
      <Background color="#adb9cd" gap={16} size={1} /><Controls showInteractive={false} />
    </ReactFlow></div>
    <div className="kb-graph-foot"><GitFork size={14} />{edges.length ? '箭头由前置知识点指向进阶知识点' : '当前节点未关联前置依赖'}</div>
  </>
}

interface Turn { id: string; question: string; text: string; retrieval?: Retrieval; status: 'asking' | 'done' | 'stopped' | 'error'; error?: string }
function Conversation({ topic, demo, initial, quizLink, missing }: { topic?: Topic; demo: boolean; initial: string; quizLink: string; missing: boolean }) {
  const [draft, setDraft] = useState(initial)
  const [turns, setTurns] = useState<Turn[]>([])
  const [running, setRunning] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const editor = useRef<HTMLTextAreaElement>(null)
  const history = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  useEffect(() => () => { controller.current?.abort(); controller.current = null }, [])
  useEffect(() => {
    if (history.current && follow.current) history.current.scrollTop = history.current.scrollHeight
  }, [turns])
  async function send(e?: FormEvent) {
    e?.preventDefault()
    const question = draft.trim()
    if (question.length < 2 || question.length > 1500 || controller.current || missing) return
    const id = crypto.randomUUID()
    const ctl = new AbortController()
    controller.current = ctl
    setDraft(''); setRunning(true); follow.current = true
    setTurns(prev => [...prev, { id, question, text: '', status: 'asking' }])
    const update = (fn: (turn: Turn) => Turn) => {
      if (controller.current === ctl) setTurns(prev => prev.map(t => t.id === id ? fn(t) : t))
    }
    try {
      await askTutor(question, topic, demo, ctl.signal, {
        onRetrieval: result => { update(t => ({ ...t, retrieval: result })); saveTrace('Tutor 知识检索', result.debug) },
        onText: text => update(t => ({ ...t, text: t.text + text })),
      })
      update(t => ({ ...t, status: 'done' }))
    } catch (cause) {
      update(t => ctl.signal.aborted ? { ...t, status: 'stopped' } : { ...t, status: 'error', error: problem(cause) })
    } finally {
      if (controller.current === ctl) { controller.current = null; setRunning(false) }
    }
  }
  const concepts = topic?.key_concepts ?? []
  const prompts = [
    concepts[0] ? '如何理解 ' + concepts[0] + ' 的工作机制？' : '什么是 Agentic RAG 混合检索？',
    concepts.length >= 2 ? concepts[0] + ' 和 ' + concepts[1] + ' 有什么联系？' : '面试中如何解释这个知识点？',
  ]
  return <section className="panel kb-chat">
    <div className="kb-topic-header">
      <div className="kb-orb"><Waypoints size={28} strokeWidth={1.7}/></div>
      <div className="kb-topic-label">{topic ? subjects[topic.subject] ?? topic.subject : '跨学科'}<span> / </span>Tutor 精讲</div>
      <h2>{topic?.name ?? '开放答疑'}</h2>
      <p>{topic?.description ?? '输入你的计算机专业问题，检索知识库并查看带有参考证据的讲解。'}</p>
      {concepts.length > 0 && <div className="kb-chips">{concepts.slice(0, 5).map(c => <span key={c}>{c}</span>)}</div>}
    </div>
    {missing && <p className="kb-warning">未找到链接中的知识点，请从目录中选择。</p>}
    <div className="kb-history" ref={history} onScroll={e => { const el = e.currentTarget; follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 55 }}>
      {turns.length === 0 && <div className="kb-suggestions"><h3><MessageCircle size={17}/>从一个问题开始</h3>{prompts.map(p => <button key={p} onClick={() => { setDraft(p); editor.current?.focus() }}>{p}<ArrowRight size={15}/></button>)}</div>}
      {turns.map(turn => <article className="kb-turn" key={turn.id}>
        <p className="kb-utterance">{turn.question}</p>
        <div className="kb-speaker"><Bot size={17}/><strong>CS-Mentor Tutor</strong>{demo && <small>本地演示</small>}</div>
        {turn.retrieval && <Evidence prefix={turn.id} result={turn.retrieval} />}
        {turn.text && <RichText text={turn.text} cite={i => showCitation(turn.id, i)} />}
        {turn.status === 'asking' && <span className="kb-thinking" role="status"><LoaderCircle size={14} className="kb-spin"/>{turn.retrieval ? '正在整理讲解…' : '正在检索知识切片…'}</span>}
        {turn.status === 'stopped' && <small className="muted">已停止生成</small>}
        {turn.status === 'error' && <div className="kb-warning" role="alert">{turn.error}<button type="button" onClick={() => { setDraft(turn.question); editor.current?.focus() }}>重新编辑</button></div>}
        {turn.status === 'done' && <div className="kb-turn-end"><small><Check size={13}/>讲解完成</small><Link to={quizLink}>针对这个考点练一题 <ArrowRight size={14}/></Link></div>}
      </article>)}
    </div>
    <form className="kb-composer" onSubmit={send}>
      <textarea aria-label="向 Tutor 提问" ref={editor} placeholder="向 Tutor 提问，或描述一个没想通的概念…" value={draft} onChange={e => setDraft(e.target.value)} maxLength={1500} rows={3}
        onKeyDown={e => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); void send() } }} />
      <div><small>Ctrl / ⌘ + Enter 发送</small>{running
        ? <button type="button" className="btn soft" onClick={() => controller.current?.abort()}><Square size={13}/>停止生成</button>
        : <button className="btn primary" disabled={draft.trim().length < 2 || missing}><ArrowUp size={16}/>发送提问</button>}</div>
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
    queryFn: () => api<{ knowledge_node_id: string; confidence: number; mastery_score: number }[]>('/profile/mastery'),
  })
  const topics = flatTopics(tree.data?.tree ?? [])
  const code = params.get('node_code')
  const topic = code ? topics.find(t => t.code === code) : topics.find(t => t.parent_id) ?? topics[0]
  const [mode, setMode] = useState<'list' | 'graph'>('list')
  const [filter, setFilter] = useState('')
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({})
  function choose(t: Topic) {
    if (topic?.code === t.code) return
    setParams({ node_code: t.code })
  }
  const quizParams = new URLSearchParams(params)
  quizParams.delete('question')
  if (topic) quizParams.set('node_code', topic.code)
  const codeById = new Map(topics.map(t => [t.id, t.code]))
  const scores: Record<string, number> = demo ? mastery : Object.fromEntries((ledger.data ?? [])
    .filter(row => row.confidence > 0 && codeById.has(row.knowledge_node_id))
    .map(row => [codeById.get(row.knowledge_node_id)!, row.mastery_score]))
  function branch(t: Topic, depth: number): ReactNode {
    const match = t.name.toLowerCase().includes(filter.trim().toLowerCase())
    const children = t.children.map(child => branch(child, depth + 1))
    if (!match && !children.some(Boolean)) return null
    const closed = !filter && (collapsed[t.code] ?? (depth === 0 && t.subject !== topic?.subject))
    return <div className="kb-branch" key={t.code}>
      <div className={'kb-branch-row ' + (depth === 0 ? 'root ' : '') + (topic?.code === t.code ? 'active' : '')}>
        {t.children.length > 0 && <button className={'kb-toggle ' + (closed ? 'closed' : '')} aria-label={(closed ? '展开' : '折叠') + t.name} aria-expanded={!closed} onClick={() => setCollapsed(previous => ({ ...previous, [t.code]: !closed }))}><ChevronDown size={15}/></button>}
        <button className="kb-topic-btn" style={{ paddingInlineStart: depth ? Math.min(depth * 12, 36) : 3 }} onClick={() => choose(t)}>
          {depth === 0 ? <BookMarked size={15}/> : <i className={'kb-dot ' + masteryGrade(scores[t.code])}/>}<span>{depth === 0 ? subjects[t.subject] ?? t.name : t.name}</span>
        </button>
      </div>
      {!closed && children}
    </div>
  }
  return <div className="kb-page">
    <header className="page-heading"><div><h1>知识图谱与答疑</h1><p>沿着知识点梳理前置关系，结合原文证据向 Tutor 提问。</p></div></header>
    <div className="kb-studio">
      <aside className="panel kb-directory"><div className="kb-panel-head"><ListTree size={19}/><h2>知识导航</h2><span>{tree.data?.total_nodes ?? '—'} 个节点</span></div>
        <div className="kb-segment"><button aria-pressed={mode === 'list'} onClick={() => setMode('list')}><BookOpen size={15}/>知识目录</button><button aria-pressed={mode === 'graph'} onClick={() => setMode('graph')}><Network size={15}/>依赖图谱</button></div>
        {tree.isLoading ? <p className="kb-empty">正在加载知识树…</p> : tree.isError ? <div className="kb-empty" role="alert">{problem(tree.error)}<button className="btn soft" onClick={() => tree.refetch()}>重新加载</button></div> : !topics.length ? <div className="kb-empty"><BookOpen/><p>知识库尚未初始化。</p><Link className="btn soft" to="/library">前往导入种子库</Link></div> : mode === 'graph' ? <TopicGraph topics={topics} selected={topic ?? topics[0]} choose={choose} mastery={scores} /> : <>
          <label className="kb-search"><Search size={15}/><input placeholder="搜索知识点" aria-label="搜索知识点" value={filter} onChange={e => setFilter(e.target.value)}/></label>
          <div className="kb-tree-list">{topics.some(t => t.name.toLowerCase().includes(filter.trim().toLowerCase())) ? tree.data?.tree.map(t => branch(t, 0)) : <p className="kb-empty">没有匹配的知识点。</p>}</div>
        </>}
        <div className="kb-legend">{[['unknown', '暂无记录'], ['weak', '薄弱'], ['learning', '巩固中'], ['learned', '已掌握']].map(([s, l]) => <span key={s}><i className={'kb-dot ' + s}/>{l}</span>)}</div>
      </aside>
      {tree.isLoading ? <section className="panel kb-empty"><CircleDot size={22}/>正在准备答疑工作区…</section> : <Conversation key={(topic?.code ?? '') + (params.get('question') ?? '') + demo} topic={topic} demo={demo} initial={params.get('question') ?? ''} quizLink={'/quiz?' + quizParams} missing={!!code && !topic}/>}
    </div>
  </div>
}
