import { useCallback, useEffect, useState } from 'react'
import { ArrowLeft, ArrowRight, AudioLines, BookOpen, Check, ChevronDown, CircleCheck, ClipboardList, Clock3, Flag, ListChecks, MessageSquare, Mic, Play, Plus, RotateCcw, Send, UserRound } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { useSession } from '../lib'
import { evaluateRound, roundFor, trackFor, tracks, type Interview as Session } from './interviewBank'
import './account-interview.css'

function readSessions(key: string): Session[] {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(key) || '[]')
    if (!Array.isArray(data)) return []
    return data.filter((s): s is Session => typeof s?.id === 'string' && tracks.some(t => t.id === s.track)
      && [2, 4, 6].includes(s.rounds) && Array.isArray(s.answers) && s.answers.every((a: unknown) => typeof a === 'string') && s.answers.length <= s.rounds
      && typeof s.draft === 'string' && Array.isArray(s.reviewed) && Number.isFinite(s.created) && Number.isFinite(s.updated))
  } catch { return [] }
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' })

function Lobby({ sessions, start, open }: { sessions: Session[]; start: (track: string, rounds: number) => void; open: (id: string) => void }) {
  const [track, setTrack] = useState(tracks[0].id)
  const [rounds, setRounds] = useState(4)
  const [archived, setArchived] = useState(false)
  const current = sessions.filter(s => s.answers.length < s.rounds)
  const history = sessions.filter(s => s.answers.length === s.rounds)
  const visible = archived ? history : current
  return <>
    <div className="page-heading"><div><h1>模拟面试</h1><p className="muted">从一个技术问题开始，在追问中练习表达与取舍。</p></div></div>
    <div className="iv-lobby">
      <section className="panel iv-start">
        <div className="iv-mic-cover" aria-hidden="true"><div className="iv-mic-orbits"><div><Mic size={32} strokeWidth={1.5} /></div></div><AudioLines size={46} strokeWidth={1} className="iv-cover-wave" /></div>
        <div className="iv-start-body"><h2>开始一场面试</h2><p className="muted">文字作答 · 本地题库与规则评估</p>
          <fieldset className="ac-options"><legend>选择面试方向</legend><div className="ac-chips">{tracks.map(t => <button key={t.id} className="ac-chip" aria-pressed={t.id === track} onClick={() => setTrack(t.id)}>{t.title}</button>)}</div></fieldset>
          <fieldset className="ac-options"><legend>问答轮数</legend><div className="ai-segment">{[2, 4, 6].map(n => <button key={n} aria-pressed={rounds === n} onClick={() => setRounds(n)}>{n} 轮</button>)}</div></fieldset>
          <button className="btn primary" onClick={() => start(track, rounds)}><Play size={16} />开始面试</button>
        </div>
      </section>
      <section className="panel iv-history">
        <div className="ai-panel-heading"><span className="ai-tile"><Clock3 size={19} /></span><div><h2>面试记录</h2><small className="muted">保存在当前浏览器</small></div></div>
        <div className="ai-tabs"><button aria-pressed={!archived} onClick={() => setArchived(false)}>进行中 <span>{current.length}</span></button><button aria-pressed={archived} onClick={() => setArchived(true)}>已归档 <span>{history.length}</span></button></div>
        {visible.length === 0 ? <div className="iv-empty"><MessageSquare size={28} strokeWidth={1.4} /><strong>{archived ? '还没有面评报告' : '暂无进行中的面试'}</strong><p>{archived ? '完成全部问答后，可在这里查看报告。' : '开始练习后，可在这里接着上次的进度作答。'}</p></div>
          : <ul className="iv-session-list">{visible.map(s => <li key={s.id}><button onClick={() => open(s.id)}><span className="iv-session-icon">{archived ? <ClipboardList size={17} /> : <Mic size={17} />}</span><span><strong>{trackFor(s).title}</strong><small>{dateFormat.format(s.updated)} · 已答 {s.answers.length}/{s.rounds} 轮</small></span><span className="iv-session-action">{archived ? '报告' : '续面'}<ArrowRight size={14} /></span></button></li>)}</ul>}
      </section>
    </div>
  </>
}

function Room({ session, update, close }: { session: Session; update: (fn: (current: Session) => Session) => void; close: () => void }) {
  const index = session.answers.length
  const current = roundFor(session, index)
  function answer() {
    const submitted = session.draft.trim()
    if (!submitted) return
    update(s => s.answers.length !== index ? s : { ...s, answers: [...s.answers, submitted], draft: '' })
  }
  return <>
    <button className="ai-back" onClick={close}><ArrowLeft size={16} />面试大厅</button>
    <div className="page-heading"><div><h1>{trackFor(session).title}</h1><p className="muted">本地模拟面试 · 文字作答</p></div><button className="btn" onClick={close}><Clock3 size={15} />暂停并返回</button></div>
    <section className="panel iv-room">
      <div className="iv-room-status"><strong><span className="iv-live" />面试进行中</strong><span>第 {index + 1} / {session.rounds} 轮 · {current.kind}</span></div>
      <div className="iv-rounds" aria-label={`已完成 ${index} 轮`}>{Array.from({ length: session.rounds }, (_, i) => <span key={i} className={i < index ? 'done' : i === index ? 'active' : ''} />)}</div>
      {index > 0 && <details className="iv-transcript"><summary>查看前 {index} 轮对话<ChevronDown size={14} /></summary>{session.answers.map((text, i) => <div key={i}><strong>第 {i + 1} 轮 · {roundFor(session, i).question}</strong><p>{text}</p></div>)}</details>}
      <div className="iv-question" key={index} aria-live="polite"><span className="iv-interviewer"><Mic size={21} /></span><div><small>技术面试官 · {current.title}</small><h2>{current.question}</h2></div></div>
      <form className="ac-form" onSubmit={e => { e.preventDefault(); answer() }}>
        <label className="field"><span className="iv-answer-title"><UserRound size={16} />你的回答</span><textarea key={index} rows={6} value={session.draft} maxLength={4000} onChange={e => { const value = e.target.value; update(s => s.answers.length === index ? { ...s, draft: value } : s) }} onKeyDown={e => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); answer() } }} placeholder="先说结论，再展开关键机制与具体例子…" /></label>
        <div className="iv-submit"><small className="muted">草稿自动保存到本机 · {session.draft.length}/4000</small><button type="submit" className="btn primary" disabled={!session.draft.trim()}>{index + 1 === session.rounds ? '结束并查看面评' : '提交并继续'}<Send size={15} /></button></div>
      </form>
    </section>
  </>
}

function Report({ session, toggleReview, close, restart }: { session: Session; toggleReview: (node: string) => void; close: () => void; restart: () => void }) {
  const rounds = session.answers.map((_, i) => evaluateRound(session, i))
  function percent(items: typeof rounds) {
    const count = items.reduce((sum, item) => sum + item.criteria.length, 0)
    return count ? Math.round(items.reduce((sum, item) => sum + item.hit.length, 0) / count * 100) : 0
  }
  const reviews = new Map<string, { node: string; title: string; missing: string[] }>()
  for (const round of rounds) {
    if (!round.missing.length) continue
    const prior = reviews.get(round.node)?.missing ?? []
    reviews.set(round.node, { node: round.node, title: round.title, missing: [...new Set([...prior, ...round.missing])] })
  }
  const reviewItems = [...reviews.values()]
  return <>
    <button className="ai-back" onClick={close}><ArrowLeft size={16} />面试大厅</button>
    <div className="page-heading"><div><h1>面评报告</h1><p className="muted">{trackFor(session).title} · {dateFormat.format(session.updated)} · {session.rounds} 轮</p></div><button className="btn" onClick={restart}><RotateCcw size={15} />再练一次</button></div>
    <div className="iv-report-layout">
      <section className="panel iv-report-hero"><span className="ai-tile"><Flag size={21} /></span><h2>采分点覆盖率</h2><div className="iv-score">{percent(rounds)}<small>%</small></div><p className="muted">本地练习按答案中的技术关键词统计命中情况。</p>
        {[{ label: '基础阐述', value: percent(rounds.filter((_, i) => i % 2 === 0)) }, { label: '延伸追问', value: percent(rounds.filter((_, i) => i % 2 === 1)) }].map(d => <div className="iv-dimension" key={d.label}><div><span>{d.label}</span><strong>{d.value}%</strong></div><span><i style={{ width: d.value + '%' }} /></span></div>)}
      </section>
      <section className="panel iv-review"><div className="ai-panel-heading"><span className="ai-tile"><ListChecks size={20} /></span><div><h2>复习任务</h2><small className="muted">根据本场遗漏的采分点整理</small></div></div>
        {reviewItems.length ? <ul>{reviewItems.map(item => <li key={item.node}><input type="checkbox" checked={session.reviewed.includes(item.node)} aria-label={`标记已复习${item.title}`} onChange={() => toggleReview(item.node)} /><div><strong>{item.title}</strong><p>{item.missing.join('、')}</p></div><Link className="ai-text-link" to={'/tutor?' + new URLSearchParams({ node_code: item.node, question: '请帮我复习' + item.missing.join('、') })}><BookOpen size={14} />去复习</Link></li>)}</ul> : <p className="ai-success"><CircleCheck size={16} />已覆盖本场全部预设采分点。</p>}
      </section>
    </div>
    <section className="panel iv-detail"><div className="ai-panel-heading"><span className="ai-tile"><MessageSquare size={19} /></span><h2>逐轮复盘</h2></div>
      {rounds.map((r, i) => <details key={i}><summary><span className="iv-index">{String(i + 1).padStart(2, '0')}</span><span><small>{r.title} · {r.kind}</small><strong>{r.question}</strong></span><ChevronDown size={16} /></summary><div className="iv-detail-body"><h3>你的回答</h3><p>{r.answer}</p><h3>采分点核对</h3><ul>{r.hit.map(label => <li key={label}><Check size={15} />已覆盖 · {label}</li>)}{r.missing.map(label => <li className="miss" key={label}><Plus size={15} />待补充 · {label}</li>)}</ul></div></details>)}
    </section>
  </>
}

function PersonalRoom({ storageKey }: { storageKey: string }) {
  const [sessions, setSessions] = useState(() => readSessions(storageKey))
  const [storageWarning, setStorageWarning] = useState(false)
  const [params, setParams] = useSearchParams()
  const selected = params.get('session')
  const active = sessions.find(s => s.id === selected)
  useEffect(() => {
    const sync = (event: StorageEvent) => { if (event.key === storageKey) setSessions(readSessions(storageKey)) }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [storageKey])
  const persist = useCallback((fn: (items: Session[]) => Session[]) => {
    const updated = fn(storageWarning ? sessions : readSessions(storageKey))
    try { localStorage.setItem(storageKey, JSON.stringify(updated)); setStorageWarning(false) }
    catch { setStorageWarning(true) }
    setSessions(updated)
  }, [sessions, storageKey, storageWarning])
  function start(track: string, rounds: number) {
    const now = Date.now()
    const session = { id: crypto.randomUUID(), track, rounds, created: now, updated: now, answers: [], draft: '', reviewed: [] }
    persist(items => [session, ...items])
    setParams({ session: session.id })
  }
  function update(fn: (current: Session) => Session) {
    persist(items => items.map(s => s.id === selected ? { ...fn(s), updated: s.answers.length < s.rounds ? Date.now() : s.updated } : s))
  }
  const close = () => setParams({})
  return <div className="ai-page">
    {storageWarning && <p className="ai-error" role="alert">浏览器未能保存面试记录，请保持页面打开以继续本次练习。</p>}
    {selected && !active && <p className="notice" role="status">当前浏览器中没有这场面试的记录。</p>}
    {!active ? <Lobby sessions={[...sessions].sort((a, b) => b.updated - a.updated)} start={start} open={id => setParams({ session: id })} />
      : active.answers.length < active.rounds ? <Room session={active} update={update} close={close} />
      : <Report session={active} close={close} restart={() => start(active.track, active.rounds)} toggleReview={node => update(s => ({ ...s, reviewed: s.reviewed.includes(node) ? s.reviewed.filter(item => item !== node) : [...s.reviewed, node] }))} />}
  </div>
}

export default function Interview() {
  const { user } = useSession()
  const storageKey = 'csm.interviews.v1.' + (user?.id || 'demo')
  return <PersonalRoom key={storageKey} storageKey={storageKey} />
}
