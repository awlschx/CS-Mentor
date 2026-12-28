import { useEffect, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { ArrowRight, ArrowUpRight, BookOpen, Check, CircleAlert, CircleCheck, Clock3, Code2, FileText, Flag, Layers, ListChecks, NotebookPen, RotateCcw, Send, SlidersHorizontal, Sparkles, SquareCheck, Star, Target } from 'lucide-react'
import { api, ApiError, saveTrace, subjects, useDemoProgress, useSession } from '../lib'
import { demoNodes, flattenTree, useDashboardDemoPlan, type PlanRead, type StudyNode } from './planData'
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
  return <span className="study-timer" title="作答用时"><Clock3 size={15}/>{String(Math.floor(seconds / 60)).padStart(2, '0')}:{String(seconds % 60).padStart(2, '0')}</span>
}

function MasteryChange({ result }: { result: Evaluation }) {
  const [value, setValue] = useState(result.mastery_before)
  useEffect(() => {
    const timer = window.setTimeout(() => setValue(result.mastery_after), 100)
    return () => window.clearTimeout(timer)
  }, [result])
  const change = pct(result.mastery_after) - pct(result.mastery_before)
  return <div className="study-mastery"><span>知识点掌握度</span><div className="study-mastery-values">{pct(result.mastery_before)}% <ArrowRight size={17}/> <strong>{pct(result.mastery_after)}%</strong> <small>{change >= 0 ? '+' : ''}{change} 个百分点</small></div>
    <div className="study-meter"><i style={{ width: `${pct(value)}%` }}/></div></div>
}

function QuizWorkspace({ params }: { params: URLSearchParams }) {
  const { demo } = useSession()
  const cache = useQueryClient()
  const demoProgress = useDemoProgress()
  const demoPlan = useDashboardDemoPlan()
  const fromCode = params.get('node_code')
  const [code, setCode] = useState(fromCode || '')
  const [type, setType] = useState<QuestionType>('short_answer')
  const [level, setLevel] = useState('')
  const [question, setQuestion] = useState<Question | null>(null)
  const [result, setResult] = useState<Evaluation | null>(null)
  const [answer, setAnswer] = useState('')
  const [preview, setPreview] = useState(false)
  const [started, setStarted] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const [illuminated, setIlluminated] = useState(false)
  const [isAdaptive, setIsAdaptive] = useState(true)
  const tree = useQuery({ queryKey: ['tree'], enabled: !demo, queryFn: () => api<{ tree: StudyNode[] }>('/knowledge/tree') })
  const nodes = demo ? demoNodes : flattenTree(tree.data?.tree || [])
  const grouped = [...new Set(nodes.map(node => node.subject))]
  const node = nodes.find(entry => entry.code === code) || (!code ? nodes.find(entry => entry.code === 'llm_agent.rag.hybrid_search') || nodes[0] : undefined)
  const nodeCode = node?.code || code
  const sameNode = nodeCode === fromCode
  const planId = sameNode ? params.get('plan_id') : null
  const planItemId = sameNode ? params.get('plan_item_id') : null
  const phase = result ? 2 : question ? 1 : 0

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
      setQuestion(next); setCode(node.code); setIsAdaptive(requested === null)
      setResult(null); setAnswer(''); setPreview(false); setIlluminated(false); setStarted(Date.now())
      saveTrace('生成练习题', { question_id: next.id, node_code: node.code, difficulty: next.difficulty, source_chunk_ids: next.source_chunk_ids, mode: demo ? 'demo' : 'api' })
    } catch (cause) {
      setError(cause instanceof ApiError && cause.status === 404 && /not found/i.test(cause.message)
        ? '当前服务尚未启用测验接口，请连接已提供 /quizzes/generate 的后端。' : errorText(cause))
    } finally { setBusy('') }
  }

  async function submit(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault()
    if (!answer.trim() || !question || !node || busy || result) return
    setBusy('submit'); setError('')
    const seconds = Math.max(0, Math.floor((Date.now() - started) / 1000))
    try {
      let diagnosis: Evaluation
      if (demo) {
        diagnosis = demoEvaluation(node, question, answer.trim(), demoProgress.mastery[node.code])
        const task = demoPlan.items.find(item => item.id === planItemId && item.knowledge_node_id === node.id)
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
  const inputsDisabled = !!busy || (!demo && !tree.data)
  return <div className="study-page">
    <header className="page-heading study-page-heading"><div><span className="eyebrow">ADAPTIVE PRACTICE</span><h1>自适应练习</h1><p>围绕当前知识点作答，查看逐项诊断与掌握度变化。</p></div>
      {result && <button className="btn" disabled={!!busy} onClick={reset}><RotateCcw size={15}/>重新选题</button>}</header>
    <ol className="study-phases">{['选择考点', '专注作答', '诊断报告'].map((label, index) => <li key={label} className={index === phase ? 'current' : index < phase ? 'passed' : ''} aria-current={index === phase ? 'step' : undefined}>
      <span>{index < phase ? <Check size={12}/> : String(index + 1).padStart(2, '0')}</span>{label}</li>)}</ol>
    {error && <div className="notice study-warning" role="alert"><CircleAlert size={17}/>{error}</div>}
    {busy && <StudyFeedback key={busy} steps={busy === 'generate' ? ['正在检索知识点证据', '正在匹配练习难度', '正在组织题目与选项'] : ['正在核对采分点', '正在整理诊断反馈', '正在更新知识点掌握度']}/>}
    {!question && <div className="study-quiz-setup">
      <form className="panel study-card" onSubmit={event => { event.preventDefault(); void generate() }}>
        <div className="study-head"><span className="study-icon"><SlidersHorizontal size={20}/></span><div><h2>设置本次练习</h2><p>选择一个知识点，生成一道针对性题目。</p></div></div>
        {!demo && tree.isError && <div className="notice study-warning" role="alert">知识树加载失败。<button type="button" className="btn" onClick={() => void tree.refetch()}>重试</button></div>}
        {!demo && tree.isSuccess && !nodes.length && <div className="notice">知识库尚未导入知识点，请先在知识库管理中导入种子资料。</div>}
        <fieldset disabled={inputsDisabled}><label className="field">练习知识点<select required value={nodeCode} onChange={event => setCode(event.target.value)}>
          {code && !node && <option value={code} disabled>当前知识点不可用，请重新选择</option>}
          {!nodes.length && <option value="">等待可用知识点</option>}
          {grouped.map(subject => <optgroup key={subject} label={subjects[subject] || subject}>{nodes.filter(entry => entry.subject === subject).map(entry => <option key={entry.id} value={entry.code}>{entry.name}</option>)}</optgroup>)}
        </select></label>
        <fieldset className="study-choices"><legend>题型</legend><div className="study-type-grid">{(Object.keys(questionTypes) as QuestionType[]).map(key => {
          const Icon = icons[key]
          return <label key={key} className={`study-type ${type === key ? 'selected' : ''}`}><input type="radio" name="type" checked={type === key} onChange={() => setType(key)}/><Icon size={18}/>{questionTypes[key]}</label>
        })}</div></fieldset>
        <label className="field">练习难度<select value={level} onChange={event => setLevel(event.target.value)}><option value="">自适应 · 根据当前掌握度匹配</option>
          {[1, 2, 3, 4, 5].map(value => <option key={value} value={value}>L{value} · {['基础', '入门', '进阶', '深入', '挑战'][value - 1]}</option>)}</select></label>
        <div className="study-actions"><button className="btn primary" disabled={!node || inputsDisabled}><Sparkles size={16}/>生成练习题</button></div></fieldset>
      </form>
      <aside className="panel study-card study-topic"><span className="study-icon"><Target size={21}/></span><small>当前练习考点</small><h2>{node?.name || '请选择知识点'}</h2>
        {node && <><p>{node.description}</p><div className="study-tags">{node.key_concepts.map(term => <span className="study-chip" key={term}>{term}</span>)}</div>
          <Link className="study-inline-link" to={tutorLink()}><BookOpen size={15}/>先复习这个考点 <ArrowUpRight size={14}/></Link></>}</aside>
    </div>}
    {question && !result && <form className="panel study-card study-answer" onSubmit={submit}>
      <div className="study-answer-head"><div className="study-meta"><span className="study-change">{questionTypes[question.question_type]}</span><span><Star size={13}/>L{question.difficulty} {isAdaptive ? '自适应' : '指定难度'}</span></div><Timer start={started}/></div>
      <small className="study-topic-name">{node?.name}</small><h2>{question.question_text}</h2>
      <fieldset disabled={!!busy}>
        {question.question_type === 'single_choice' ? <fieldset className="study-choices"><legend>选择一个答案</legend><div className="study-options">{question.options?.map(option => <label key={option.key} className={`study-option ${answer === option.key ? 'selected' : ''}`}>
          <input type="radio" name="answer" value={option.key} checked={answer === option.key} onChange={() => setAnswer(option.key)}/><b>{option.key}</b><span>{option.text}</span>{answer === option.key && <Check size={16}/>}</label>)}</div></fieldset> :
          <div className="study-editor"><div className="study-answer-toolbar"><label htmlFor="quiz-answer">你的作答</label><button type="button" className="study-chip" onClick={() => setPreview(!preview)}>{preview ? '继续编辑' : '预览 Markdown'}</button></div>
          {preview ? <div className="study-preview"><ReactMarkdown remarkPlugins={[remarkGfm]}>{answer || '还没有输入答案。'}</ReactMarkdown></div> :
            <textarea id="quiz-answer" rows={9} maxLength={8000} value={answer} onChange={event => setAnswer(event.target.value)} placeholder={question.question_type === 'coding' ? '写下你的代码、复杂度分析与实现思路…' : '写下你的理解，可以结合例子说明…'}
              onKeyDown={event => { if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); void submit() } }}/>}
            <div className="study-answer-foot"><small>Ctrl / ⌘ + Enter 提交</small><small>{answer.length} / 8000</small></div></div>}
        <div className="study-actions"><button type="button" className="btn" onClick={reset}>重新选题</button><button type="submit" className="btn primary" disabled={!answer.trim() || !!busy}><Send size={15}/>提交作答</button></div>
      </fieldset>
    </form>}
    {result && question && <>
      <section className="panel study-grade"><div><div className="study-grade-label"><Flag size={15}/>本次得分</div><div className="study-score">{result.score}<small>/ 100</small>
        <span className={`study-status ${result.is_correct ? 'completed' : 'draft'}`}>{result.is_correct ? '已达标' : '待巩固'}</span></div></div><MasteryChange result={result}/></section>
      {illuminated && <div className="notice" role="status"><CircleCheck size={16}/>已点亮本周计划节点。</div>}
      <section className="panel study-card"><div className="study-head"><span className="study-icon"><ListChecks size={21}/></span><div><h2>采分点核对</h2><p>{node?.name} · {questionTypes[question.question_type]} · L{question.difficulty}</p></div></div>
        <div className="study-rubric">{[{ title: '已命中', list: result.matched_points, mode: 'hit' }, { title: '待补充', list: result.missing_points, mode: 'miss' }].map(group =>
          <div className={`study-rubric-box ${group.mode}`} key={group.mode}><h3>{group.mode === 'hit' ? <CircleCheck size={16}/> : <CircleAlert size={16}/>} {group.title} · {group.list.length}</h3>
            {group.list.length ? <ul>{group.list.map((point, index) => <li key={index}>{point}</li>)}</ul> : <p>{group.mode === 'hit' ? '本次尚未命中采分点。' : '本次采分点已全部覆盖。'}</p>}</div>)}</div>
        {result.misconceptions.length > 0 && <div className="study-misconceptions"><h3><CircleAlert size={16}/>概念误区</h3><ul>{result.misconceptions.map((point, index) => <li key={index}>{point}</li>)}</ul></div>}
      </section>
      <section className="panel study-card"><div className="study-head"><span className="study-icon"><NotebookPen size={20}/></span><div><h2>导师点评</h2><p>{demo ? '演示模式按本地关键词与选项核对作答。' : '根据本次作答与采分标准生成。'}</p></div></div>
        <p>{result.feedback}</p><details className="study-history"><summary>查看题目、作答与参考答案</summary><h3>练习题目</h3><p>{question.question_text}</p>
          <h3>你的作答</h3><ReactMarkdown remarkPlugins={[remarkGfm]}>{answer}</ReactMarkdown><h3>参考答案</h3><ReactMarkdown remarkPlugins={[remarkGfm]}>{result.reference_answer}</ReactMarkdown><h3>完整采分标准</h3>
          <ul>{result.scoring_rubric.map((point, index) => <li key={index}>{point}</li>)}</ul></details>
        <div className="study-actions"><Link className="btn" to="/planner">返回计划</Link>
          {result.next_action === 'retry_easier' || result.next_action === 'advance' ? <button className="btn primary" disabled={!!busy} onClick={() => void generate(result.next_action === 'advance' ? Math.min(5, question.difficulty + 1) : Math.max(1, question.difficulty - 1))}>
            {result.next_action === 'advance' ? question.difficulty === 5 ? '再练一道挑战题' : '挑战更高难度' : question.difficulty === 1 ? '再练一道基础题' : '降低难度再练'}<ArrowRight size={15}/></button> :
            <Link className="btn primary" to={tutorLink()}>带着遗漏点去精讲<ArrowRight size={15}/></Link>}</div>
      </section>
    </>}
  </div>
}

export default function Quiz() {
  const [params] = useSearchParams()
  const { demo, user } = useSession()
  return <QuizWorkspace key={`${demo ? 'demo' : user?.id}-${params}`} params={params}/>
}
