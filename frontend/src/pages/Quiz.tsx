import { useEffect, useState, useRef } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import Content from '../Content'
import {
  ArrowRight, BookOpen, Check, ChevronDown, ChevronRight, CircleAlert, CircleCheck, Clock3, Code2, Cpu,
  Database, FileText, Globe2, Layers, Network, RotateCcw, Send, Sparkles, SquareCheck, Target, Timer as Stopwatch,
} from 'lucide-react'
import { useWorkspace } from '../workspace'
import { api, saveTrace, subjects, useDemoProgress, useSession } from '../lib'
import type { PlanRead, StudyNode } from './planData'
import { demoEvaluation, demoQuestion, questionTypes, type Evaluation, type Question, type QuestionType } from './quizData'
import { errorText, StudyFeedback } from './StudyFeedback'
import './planner-quiz.css'

const icons = { single_choice: SquareCheck, short_answer: FileText, scenario: Layers, coding: Code2 }
const pct = (value: number) => Math.round(value * 100)

function Timer({ start }: { start: number }) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  const seconds = Math.max(0, Math.floor((now - start) / 1000))
  return <span className="study-timer" title="作答用时"><Stopwatch size={15}/>{String(Math.floor(seconds / 60)).padStart(2, '0')}:{String(seconds % 60).padStart(2, '0')}</span>
}

function MasteryChange({ result }: { result: Evaluation }) {
  const [value, setValue] = useState(result.mastery_before)
  useEffect(() => {
    const timer = window.setTimeout(() => setValue(result.mastery_after), 100)
    return () => window.clearTimeout(timer)
  }, [result])
  const change = pct(result.mastery_after) - pct(result.mastery_before)
  return <div className="study-mastery"><span>知识点掌握度</span>
    <div className="study-mastery-values">{pct(result.mastery_before)}% <ArrowRight size={17}/> <strong>{pct(result.mastery_after)}%</strong> <small className={change < 0 ? 'loss' : ''}>{change >= 0 ? '+' : ''}{change} 个百分点</small></div>
    <div className="study-meter"><i style={{ width: `${pct(value)}%` }}/></div></div>
}

const subjectIcons = { llm_agent: Sparkles, database: Database, network: Globe2, os: Cpu, dsa: Network }
const levels = ['自适应', '基础', '入门', '进阶', '深入', '挑战']

function QuizSetup({ data, node, type, level, busy, onCode, onType, onLevel, onStart, tutorLink }: {
  data: ReturnType<typeof useWorkspace>
  node?: StudyNode
  type: QuestionType
  level: number
  busy: boolean
  onCode: (code: string) => void
  onType: (type: QuestionType) => void
  onLevel: (level: number) => void
  onStart: () => void
  tutorLink: string
}) {
  const { nodes, records, due } = data
  const topicPicker = useRef<HTMLSelectElement>(null)
  const grouped = [...new Set(nodes.map(entry => entry.subject))]
  const record = records.find(entry => entry.knowledge_node_id === node?.id)
  const reviews = due.map(r => nodes.find(entry => entry.id === r.knowledge_node_id))
    .filter((entry): entry is StudyNode => !!entry && entry !== node)
  return <div className="study-setup">
    <form className="panel study-settings" onSubmit={e => { e.preventDefault(); onStart() }}>
      <fieldset disabled={busy || !nodes.length}>
        <legend>练习学科</legend>
        <div className="study-subjects">
          {grouped.map(subject => {
            const Icon = subjectIcons[subject as keyof typeof subjectIcons] ?? BookOpen
            const selected = subject === node?.subject
            return <button type="button" key={subject} aria-pressed={selected}
              onClick={() => { if (!selected) onCode(nodes.find(entry => entry.subject === subject)!.code) }}>
              <Icon size={16}/>{subjects[subject] ?? subject}
            </button>
          })}
        </div>
        <label className="field">知识点
          <select ref={topicPicker} required value={node?.code || ''} onChange={e => onCode(e.target.value)}>
            {!node && <option value="" disabled>{nodes.length ? '找不到原考点，请重新选择' : '暂无可用知识点'}</option>}
            {grouped.map(subject => <optgroup key={subject} label={subjects[subject] || subject}>
              {nodes.filter(entry => entry.subject === subject).map(entry => <option key={entry.id} value={entry.code}>{entry.name}</option>)}
            </optgroup>)}
          </select>
        </label>
        <fieldset>
          <legend>题型</legend>
          <div className="study-types">{(Object.keys(questionTypes) as QuestionType[]).map(key => {
            const Icon = icons[key]
            return <label className={type === key ? 'selected' : ''} key={key}>
              <input type="radio" name="type" checked={type === key} onChange={() => onType(key)}/>
              <Icon size={22}/>{questionTypes[key]}
              {type === key && <Check size={13} aria-hidden="true"/>}
            </label>
          })}</div>
        </fieldset>
        <fieldset>
          <legend>难度</legend>
          <div className="study-levels">{levels.map((label, index) =>
            <label key={label} className={level === index ? 'selected' : ''}>
              <input type="radio" name="level" checked={level === index} onChange={() => onLevel(index)}/>
              {!index && <Sparkles size={14}/>}{label}
            </label>)}</div>
          <p className="study-help">{level ? `按指定难度 L${level} 生成一道${questionTypes[type]}。` : '根据你对这个知识点的掌握度自动匹配难度。'}</p>
        </fieldset>
        <div className="study-actions">
          <button className="btn primary" disabled={!node || busy}>开始练习<ArrowRight size={16}/></button>
        </div>
      </fieldset>
    </form>
    <aside className="study-side">
      <section className="panel study-topic">
        <div className="study-kicker"><Target size={17}/>当前考点</div>
        <h2>{node?.name || '请选择知识点'}</h2>
        {node && <>
          <div className="study-meta">掌握度 <strong>{record ? pct(record.mastery_score) + '%' : '尚未练习'}</strong></div>
          <div className="study-meter"><i style={{width: pct(record?.mastery_score ?? 0) + '%'}}/></div>
          {node.description && <p>{node.description}</p>}
          <div className="study-concepts">{node.key_concepts.map(term => <span key={term}>{term}</span>)}</div>
          <Link className="study-link" to={tutorLink}><BookOpen size={15}/>先复习这个考点 <ChevronRight size={14}/></Link>
        </>}
      </section>
      {reviews.length > 0 && <section className="panel study-review-list">
        <h2><Clock3 size={16}/>待复习考点</h2>
        {reviews.map(item => <button key={item.id} disabled={busy} onClick={() => {
          onCode(item.code)
          topicPicker.current?.focus({ preventScroll: true })
          topicPicker.current?.scrollIntoView({ block: 'nearest' })
        }}>
          {item.name}<ChevronRight size={15}/>
        </button>)}
      </section>}
    </aside>
  </div>
}

function Answer({ node, question, busy, started, answer, adaptive, onAnswer, onSubmit, onReset }: {
  node?: StudyNode
  question: Question
  busy: boolean
  started: number
  answer: string
  adaptive: boolean
  onAnswer: (value: string) => void
  onSubmit: () => void
  onReset: () => void
}) {
  const [preview, setPreview] = useState(false)
  return <form className="panel study-answer" onSubmit={event => { event.preventDefault(); onSubmit() }}>
    <div className="study-answer-head">
      <div className="study-meta">
        <span className="study-badge">{questionTypes[question.question_type]}</span>
        <span>{adaptive ? '自适应' : '指定难度'} · L{question.difficulty}</span>
        <span>{node?.name}</span>
      </div>
      <Timer start={started}/>
    </div>
    <div className="study-stem"><Content>{question.question_text}</Content></div>
    <fieldset disabled={busy}>
      {question.question_type === 'single_choice' ? <fieldset>
        <legend>选择一个答案</legend>
        <div className="study-options">{question.options?.map(option =>
          <label key={option.key} className={answer === option.key ? 'selected' : ''}>
            <input type="radio" name="answer" checked={answer === option.key} onChange={() => onAnswer(option.key)}/>
            <b>{option.key}</b><span>{option.text}</span>{answer === option.key && <Check size={16}/>}
          </label>)}
        </div>
      </fieldset> : <div className="study-editor">
        <div className="study-editor-head">
          <label htmlFor="quiz-answer">你的作答</label>
          <button type="button" className="study-link" onClick={() => setPreview(!preview)}>{preview ? '继续编辑' : '预览 Markdown'}</button>
        </div>
        {preview ? <div className="study-preview"><Content>{answer || '还没有输入答案。'}</Content></div>
          : <textarea id="quiz-answer" rows={9} maxLength={8000} value={answer} onChange={e => onAnswer(e.target.value)}
            className={question.question_type === 'coding' ? 'coding' : ''}
            placeholder={question.question_type === 'coding' ? '写下代码、复杂度分析和实现思路…' : '写下你的理解，可以结合例子说明…'}
            onKeyDown={e => {
              if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) {
                e.preventDefault()
                onSubmit()
              }
            }}/>}
        <div className="study-editor-foot"><span>Ctrl / ⌘ + Enter 提交</span><span>{answer.length} / 8000</span></div>
      </div>}
      <div className="study-actions">
        <button type="button" className="btn" onClick={onReset}>重新选题</button>
        <button type="submit" className="btn primary" disabled={!answer.trim() || busy}><Send size={15}/>提交作答</button>
      </div>
    </fieldset>
  </form>
}

function Report({ question, result, answer, busy, illuminated, tutorLink, onRetry }: {
  question: Question
  result: Evaluation
  answer: string
  busy: boolean
  illuminated: boolean
  tutorLink: string
  onRetry: (difficulty: number) => void
}) {
  const { demo } = useSession()
  const harder = result.next_action === 'advance'
  const option = question.options?.find(item => item.key === answer)
  return <div className="study-report">
    <div className="panel study-grade">
      <div>本次得分
        <div className="study-score">
          <strong>{result.score}</strong> / 100
          <span className={result.is_correct ? 'study-badge' : 'study-badge amber'}>{result.is_correct ? '已达标' : '待巩固'}</span>
        </div>
      </div>
      <MasteryChange result={result}/>
    </div>
    {illuminated && <StudyFeedback tone="success">已达到目标掌握度，这项学习任务已完成。</StudyFeedback>}
    <section className="panel study-breakdown">
      <h2>导师点评</h2>
      <p>{result.feedback}</p>
      {demo && <small>演示模式按本地关键词或所选选项评分。</small>}
      <div className="study-rubric">
        {[{ title: '已答对', list: result.matched_points, mode: 'hit' }, { title: '待补充', list: result.missing_points, mode: 'miss' }].map(group =>
          <div key={group.mode} className={group.mode}>
            <h3>{group.mode === 'hit' ? <CircleCheck size={16}/> : <CircleAlert size={16}/>}{group.title} · {group.list.length}</h3>
            {group.list.length ? <ul>{group.list.map((point, index) => <li key={index}>{point}</li>)}</ul>
              : <p>{group.mode === 'hit' ? '暂未答到采分点。' : '已覆盖全部采分点。'}</p>}
          </div>)}
      </div>
      {!!result.misconceptions.length && <div className="study-mistakes">
        <h3><CircleAlert size={16}/>概念误区</h3>
        <ul>{result.misconceptions.map((point, index) => <li key={index}>{point}</li>)}</ul>
      </div>}
      <details className="study-details">
        <summary>对照题目、作答与参考答案<ChevronDown size={15}/></summary>
        <h3>练习题目</h3>
        <Content>{question.question_text}</Content>
        <h3>你的作答</h3>
        <Content>{option ? option.key + ' · ' + option.text : answer}</Content>
        <h3>参考答案</h3>
        <Content>{result.reference_answer}</Content>
        <h3>完整采分标准</h3>
        <ul>{result.scoring_rubric.map((point, index) => <li key={index}>{point}</li>)}</ul>
      </details>
      <div className="study-actions">
        <Link className="btn" to="/planner">返回计划</Link>
        {harder || result.next_action === 'retry_easier' ?
          <button className="btn primary" disabled={busy}
            onClick={() => onRetry(harder ? Math.min(5, question.difficulty + 1) : Math.max(1, question.difficulty - 1))}>
            {harder ? question.difficulty === 5 ? '再练一道挑战题' : '挑战更高难度' : question.difficulty === 1 ? '再练一道基础题' : '降低难度再练'}
            <ArrowRight size={15}/>
          </button> : <Link className="btn primary" to={tutorLink}>复习遗漏的知识点<ArrowRight size={15}/></Link>}
      </div>
    </section>
  </div>
}

function QuizWorkspace({ params }: { params: URLSearchParams }) {
  const { demo } = useSession()
  const cache = useQueryClient()
  const demoProgress = useDemoProgress()
  const data = useWorkspace()
  const { nodes, plan } = data
  const heading = useRef<HTMLHeadingElement>(null)
  const fromCode = params.get('node_code')
  const [code, setCode] = useState(fromCode || '')
  const [type, setType] = useState<QuestionType>('short_answer')
  const [level, setLevel] = useState(0)
  const [question, setQuestion] = useState<Question | null>(null)
  const [result, setResult] = useState<Evaluation | null>(null)
  const [answer, setAnswer] = useState('')
  const [started, setStarted] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const [illuminated, setIlluminated] = useState(false)
  const [isAdaptive, setIsAdaptive] = useState(true)
  const node = nodes.find(entry => entry.code === code) || (!code ? nodes.find(entry => entry.code === 'llm_agent.rag.hybrid_search') || nodes[0] : undefined)
  const nodeCode = node?.code || code
  const sameNode = nodeCode === fromCode
  const linkedTask = plan?.items.find(item => item.knowledge_node_id === node?.id)
  const linkedId = sameNode && params.get('plan_item_id')
  const planItemId = linkedId || linkedTask?.id || null
  const planId = (sameNode && params.get('plan_id')) || (linkedTask && (!linkedId || linkedTask.id === linkedId) ? plan?.id : null) || null
  const phase = result ? 2 : question ? 1 : 0

  useEffect(() => {
    if (busy || error || phase > 0) heading.current?.scrollIntoView({ block: 'start' })
  }, [phase, error, busy])

  async function generate(override?: number) {
    if (!node || busy) return
    setBusy('generate'); setError('')
    const requested = override ?? (level ? Number(level) : null)
    try {
      let next: Question
      if (demo) {
        const mastery = demoProgress.mastery[node.code] ?? 0
        const adjustment = mastery < 0.35 ? -1 : mastery >= 0.75 ? 1 : 0
        const difficulty = requested ?? Math.min(5, Math.max(1, node.difficulty + adjustment))
        next = demoQuestion(node, type, difficulty, planItemId)
      } else {
        next = await api<Question>('/quizzes/generate', { method: 'POST', body: JSON.stringify({
          knowledge_node_code: node.code, difficulty: requested, question_type: type, plan_item_id: planItemId,
        }) })
      }
      if (next.question_type === 'single_choice' && !next.options?.length) {
        throw new Error('这道单选题缺少选项，请重新出题。')
      }
      setQuestion(next); setCode(node.code); setIsAdaptive(requested === null)
      setResult(null); setAnswer(''); setIlluminated(false); setStarted(Date.now())
      saveTrace('生成练习题', { question_id: next.id, node_code: node.code, difficulty: next.difficulty, source_chunk_ids: next.source_chunk_ids, mode: demo ? 'demo' : 'api' })
    } catch (cause) {
      setError(errorText(cause))
    } finally { setBusy('') }
  }

  async function submit() {
    if (!answer.trim() || !question || !node || busy || result) return
    setBusy('submit'); setError('')
    const seconds = Math.max(0, Math.floor((Date.now() - started) / 1000))
    try {
      let diagnosis: Evaluation
      if (demo) {
        diagnosis = demoEvaluation(node, question, answer.trim(), demoProgress.mastery[node.code])
        const task = plan?.items.find(item => item.id === planItemId && item.knowledge_node_id === node.id)
        if (task && diagnosis.mastery_after >= task.target_mastery && task.status !== 'completed') {
          demoProgress.complete(node.code); setIlluminated(true)
        }
        demoProgress.setMastery(node.code, diagnosis.mastery_after)
        demoProgress.recordReview(node.code, diagnosis.score, diagnosis.misconceptions)
      } else {
        const oldPlan = cache.getQueryData<PlanRead | null>(['plan'])
        const task = oldPlan?.items.find(item => item.id === planItemId)
        diagnosis = await api<Evaluation>(`/quizzes/${question.id}/submit`, { method: 'POST',
          body: JSON.stringify({ user_answer: answer.trim(), plan_id: planId, time_spent_seconds: seconds }) })
        if (task && task.status !== 'completed' && diagnosis.mastery_after >= task.target_mastery) {
          void cache.fetchQuery({ queryKey: ['plan'], staleTime: 0, queryFn: () => api<PlanRead>('/plans/current') })
            .then(plan => setIlluminated(plan.items.some(item => item.id === planItemId && item.status === 'completed'))).catch(() => {})
        }
      }
      setResult(diagnosis)
      for (const key of ['profile', 'plan', 'mastery']) void cache.invalidateQueries({ queryKey: [key] })
      saveTrace('提交测验与掌握度更新', { attempt_id: diagnosis.attempt_id, score: diagnosis.score, mastery_before: diagnosis.mastery_before,
        mastery_after: diagnosis.mastery_after, next_action: diagnosis.next_action, mode: demo ? 'demo' : 'api' })
    } catch (cause) { setError(errorText(cause)) } finally { setBusy('') }
  }
  function tutorLink() {
    const query = new URLSearchParams({ node_code: nodeCode })
    if (planId) query.set('plan_id', planId)
    if (planItemId) query.set('plan_item_id', planItemId)
    if (result?.missing_points.length) query.set('question', `请结合实例解释这些遗漏的采分点：${result.missing_points.join('；')}`.slice(0, 1500))
    return `/tutor?${query}`
  }
  function reset() { setQuestion(null); setResult(null); setError(''); setIlluminated(false); setAnswer('') }

  return <div className="study-page">
    <header className="page-heading">
      <div>
        <h1 ref={heading}>{['自适应练习', '专注作答', '练习报告'][phase]}</h1>
        {!question && <p>选一个知识点做一道题，提交后查看逐项反馈。</p>}
        {result && question && <p>{node?.name} · {questionTypes[question.question_type]} · L{question.difficulty}</p>}
      </div>
      {result ? <button className="btn" disabled={!!busy} onClick={reset}><RotateCcw size={15}/>重新选题</button> :
        <ol className="study-phases">{['选择考点', '专注作答', '查看反馈'].map((label, i) =>
          <li key={label} className={i <= phase ? 'current' : ''} aria-current={i === phase ? 'step' : undefined}>
            <span>{i < phase ? <Check size={12}/> : i + 1}</span>{label}
          </li>)}
        </ol>}
    </header>
    {error && <StudyFeedback tone="warning">{error}</StudyFeedback>}
    {busy && <StudyFeedback>{busy === 'generate' ? '正在为你出题…' : '正在核对采分点并整理反馈…'}</StudyFeedback>}
    {!question && (!nodes.length ? data.loading ? <StudyFeedback>正在加载知识点…</StudyFeedback> :
      data.error ? <StudyFeedback tone="warning">
        加载知识点失败。<button className="study-link" onClick={() => void data.retry()}>重试</button>
      </StudyFeedback> : <StudyFeedback tone="warning">暂无可练习知识点，请先在知识库导入资料。</StudyFeedback> :
      <QuizSetup data={data} node={node} type={type} level={level} busy={!!busy} onCode={setCode}
        onType={setType} onLevel={setLevel} onStart={generate} tutorLink={tutorLink()}/>)}
    {question && !result && <Answer key={question.id} node={node} question={question} started={started} adaptive={isAdaptive}
      answer={answer} onAnswer={setAnswer} busy={!!busy} onSubmit={submit} onReset={reset}/>}
    {question && result && <Report question={question} result={result} answer={answer}
      busy={!!busy} illuminated={illuminated} tutorLink={tutorLink()} onRetry={generate}/>}
  </div>
}

export default function Quiz() {
  const [params] = useSearchParams()
  const { demo, user } = useSession()
  return <QuizWorkspace key={`${demo ? 'demo' : user?.id}-${params}`} params={params}/>
}
