import { useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft, ArrowRight, BookOpen, Check, ChevronDown, CircleAlert, CircleCheck, ClipboardCheck, Cpu, Database,
  FileText, History, Laptop, LoaderCircle, MessagesSquare, Mic, Pause, Plus, RotateCcw, Send, Sparkles, Square, Target, Upload, Waypoints,
} from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, apiResponse, saveTrace, subjects, useSession } from '../lib'
import { errorText, StudyFeedback } from './StudyFeedback'
import { evaluateRound, interviewOutline, roundFor, trackFor, tracks, type Interview as Session } from './interviewBank'
import './account-interview.css'

/* ---------- Backend DTO Types ---------- */
interface PublicTurn {
  turn_index: number
  question: string
  is_followup: boolean
  answer: string | null
}

interface PublicSession {
  id: string
  status: 'in_progress' | 'completed' | string
  current_turn: number
  max_turns: number
  turns: PublicTurn[]
}

interface TurnEvaluation {
  score: number
  matched_points: string[]
  missing_points: string[]
  misconceptions: string[]
  feedback: string
  followup_reason: string | null
}

interface ReviewTurn extends PublicTurn {
  node_code: string | null
  node_name: string | null
  subject: string | null
  difficulty: number
  scoring_rubric: string[]
  evaluation: TurnEvaluation | null
}

interface InterviewReport {
  id: string
  target_role: string
  status: 'completed'
  completed_at: string
  report: {
    summary: string
    overall_score: number | null
    dimension_scores: { name: string; score: number }[]
    review_tasks: { title: string; suggestion: string; node_code: string | null }[]
  }
  turns: ReviewTurn[]
}

interface ParsedResume {
  summary: string
  tech_stack: string[]
  projects: { name: string; role?: string | null; tech_stack: string[]; summary: string }[]
}

interface ProfileWithResume {
  target_role: string
  focus_subjects: string[]
  resume_parsed_json: ParsedResume | null
}

interface TranscriptionResponse {
  text: string
  raw_text?: string | null
  post_corrected?: boolean
  model: string
  latency_ms: number
}

interface SkillGapItem {
  node_code: string | null
  node_name: string
  subject: string | null
  current_mastery: number
  priority: 'high' | 'medium'
  suggestion: string
}

interface SkillGapReport {
  target_role: string
  match_score: number
  summary: string
  matched_strengths: string[]
  skill_gaps: SkillGapItem[]
  resume_probe_angles: string[]
}

interface StreamStageEvent {
  node: string
  label: string
  turn_index?: number
  is_followup?: boolean
}

async function streamInterviewAnswer(
  sessionId: string,
  answer: string,
  observer: {
    onStage: (stage: StreamStageEvent) => void
    onToken: (chunk: string) => void
  },
): Promise<{ session: PublicSession; nodes: string[] }> {
  const response = await apiResponse(`/interviews/${sessionId}/answer/stream`, {
    method: 'POST',
    headers: { Accept: 'text/event-stream' },
    body: JSON.stringify({ answer }),
  })
  if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) {
    throw new Error('服务未返回面试流式事件，请检查后端连接。')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let finalSession: PublicSession | null = null
  const nodes: string[] = []

  function processFrame(frame: string) {
    const lines = frame.split(/\r?\n/)
    const event = lines.find(l => l.startsWith('event:'))?.slice(6).trim()
    const data = lines
      .filter(l => l.startsWith('data:'))
      .map(l => l.slice(5).trimStart())
      .join('\n')
    if (!event || !data) return
    const payload = JSON.parse(data)
    if (event === 'stage' && payload?.node) {
      nodes.push(String(payload.node))
      observer.onStage(payload as StreamStageEvent)
    } else if (event === 'token' && typeof payload?.content === 'string') {
      observer.onToken(payload.content)
    } else if (event === 'done' && payload?.session) {
      finalSession = payload.session as PublicSession
    } else if (event === 'error') {
      throw new Error(payload?.detail || '模拟面试流式推进失败。')
    }
  }

  try {
    while (!finalSession) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      let boundary: RegExpExecArray | null
      while ((boundary = /\r?\n\r?\n/.exec(buffer)) !== null) {
        processFrame(buffer.slice(0, boundary.index))
        buffer = buffer.slice(boundary.index + boundary[0].length)
      }
      if (done) {
        if (buffer.trim()) processFrame(buffer)
        break
      }
    }
    if (!finalSession) {
      throw new Error('面试事件流意外中断，请刷新页面恢复断点。')
    }
    return { session: finalSession, nodes }
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}

function pickAudioMime(): { mime: string; ext: string } {
  if (typeof MediaRecorder === 'undefined') return { mime: '', ext: 'webm' }
  const candidates: [string, string][] = [
    ['audio/webm;codecs=opus', 'webm'],
    ['audio/webm', 'webm'],
    ['audio/ogg;codecs=opus', 'ogg'],
    ['audio/mp4', 'm4a'],
  ]
  for (const [mime, ext] of candidates) {
    if (MediaRecorder.isTypeSupported(mime)) return { mime, ext }
  }
  return { mime: '', ext: 'webm' }
}

function VoiceAnswerControl({
  disabled,
  questionHint,
  onTranscribed,
}: {
  disabled: boolean
  questionHint?: string
  onTranscribed: (text: string) => void
}) {
  const supported =
    typeof window !== 'undefined' &&
    typeof MediaRecorder !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia)

  const [phase, setPhase] = useState<'idle' | 'recording' | 'transcribing'>('idle')
  const [seconds, setSeconds] = useState(0)
  const [voiceError, setVoiceError] = useState('')

  const recorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<BlobPart[]>([])
  const timerRef = useRef<number | null>(null)
  const discardRef = useRef(false)

  const releaseHardware = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current)
      timerRef.current = null
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => track.stop())
      streamRef.current = null
    }
    recorderRef.current = null
  }, [])

  useEffect(() => () => releaseHardware(), [releaseHardware])

  async function startRecording() {
    if (!supported || disabled || phase !== 'idle') return
    setVoiceError('')
    discardRef.current = false
    chunksRef.current = []

    try {
      let stream: MediaStream
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
            channelCount: 1,
            sampleRate: 16000,
          },
        })
      } catch {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      }
      streamRef.current = stream
      const { mime, ext } = pickAudioMime()
      let recorder: MediaRecorder
      try {
        recorder = mime
          ? new MediaRecorder(stream, { mimeType: mime, audioBitsPerSecond: 128_000 })
          : new MediaRecorder(stream, { audioBitsPerSecond: 128_000 })
      } catch {
        recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream)
      }
      recorderRef.current = recorder

      recorder.ondataavailable = event => {
        if (event.data && event.data.size > 0) chunksRef.current.push(event.data)
      }

      recorder.onstop = async () => {
        const collected = chunksRef.current
        chunksRef.current = []
        const actualType = recorder.mimeType || mime || 'audio/webm'
        releaseHardware()

        if (discardRef.current) {
          setPhase('idle')
          return
        }

        const blob = new Blob(collected, { type: actualType })
        if (!blob.size) {
          setVoiceError('未采集到有效音频，请检查麦克风后重试。')
          setPhase('idle')
          return
        }

        setPhase('transcribing')
        try {
          const form = new FormData()
          form.append('file', blob, `interview_voice.${ext}`)
          if (questionHint?.trim()) {
            form.append('question_hint', questionHint.trim().slice(0, 1000))
          }
          const res = await api<TranscriptionResponse>('/interviews/transcribe', {
            method: 'POST',
            body: form,
          })
          saveTrace('面试语音转写', {
            asr_model: res.model,
            latency_ms: res.latency_ms,
            chars: res.text.length,
            post_corrected: Boolean(res.post_corrected),
          })
          onTranscribed(res.text)
        } catch (err) {
          setVoiceError(errorText(err))
        } finally {
          setPhase('idle')
        }
      }

      recorder.start(250)
      setSeconds(0)
      setPhase('recording')
      timerRef.current = window.setInterval(() => setSeconds(s => s + 1), 1000)
    } catch {
      releaseHardware()
      setPhase('idle')
      setVoiceError('无法访问麦克风，请在浏览器地址栏允许麦克风权限。')
    }
  }

  function stopAndTranscribe() {
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      discardRef.current = false
      recorderRef.current.stop()
    }
  }

  function cancelRecording() {
    discardRef.current = true
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop()
    } else {
      releaseHardware()
      setPhase('idle')
    }
  }

  if (!supported) return null

  const timeStr = `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`

  return <>
    <div className="iv-voice">
      {phase === 'idle' && (
        <button type="button" className="iv-voice-btn" disabled={disabled} onClick={startRecording}>
          <Mic size={14} />语音口述输入
        </button>
      )}
      {phase === 'recording' && (
        <>
          <button type="button" className="iv-voice-btn recording" onClick={stopAndTranscribe}>
            <i className="iv-voice-dot" aria-hidden="true" />
            <span>正在录音 {timeStr} · 点击转文字</span>
            <Square size={12} />
          </button>
          <button type="button" className="iv-voice-cancel" onClick={cancelRecording}>
            取消
          </button>
        </>
      )}
      {phase === 'transcribing' && (
        <button type="button" className="iv-voice-btn" disabled>
          <LoaderCircle size={14} className="iv-voice-spin" />正在识别语音…
        </button>
      )}
    </div>
    {voiceError && <p role="alert" className="iv-voice-err">{voiceError}</p>}
  </>
}

const liveTracks = [
  {
    id: 'agent',
    title: 'Agent 应用开发工程师',
    subjects: ['llm_agent', 'database'],
    outline: ['RAG 混合检索与防幻觉', 'LangGraph 状态机与断点恢复', '数据库事务并发与向量索引'],
  },
  {
    id: 'backend',
    title: '后端开发工程师',
    subjects: ['database', 'network', 'os'],
    outline: ['InnoDB 索引与 MVCC 并发控制', 'TCP 可靠传输与连接状态机', 'Linux I/O 多路复用与虚拟内存'],
  },
  {
    id: 'cs',
    title: '计算机核心基础',
    subjects: ['os', 'network', 'database', 'dsa'],
    outline: ['操作系统进程调度与内存管理', '计算机网络核心协议栈', '数据结构复杂度与数据库原理'],
  },
]

const sampleResumeText = `## 专业技能
熟练掌握 Python、FastAPI、PostgreSQL、pgvector、Redis 与 Docker。

## CS-Mentor 自适应学习与模拟面试 Agent
- 基于 LangGraph 与 AsyncPostgresSaver 实现多轮动态追问、Human-in-the-loop 挂起与断点恢复
- 基于 PostgreSQL HNSW 向量索引与 GIN 全文索引构建 RRF 混合检索，结合 InnoDB MVCC 保障数据一致性`

function readReviewedSet(key: string): string[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(key) || '[]')
    return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === 'string') : []
  } catch {
    return []
  }
}

const sampleJobDescription = `岗位名称：AI Agent 应用开发工程师
岗位职责与要求：
1. 熟练掌握 Python、FastAPI 异步后端开发，具备 Redis 分布式锁、接口限流与 Docker 容器化工程经验；
2. 深入理解 RAG 混合检索（pgvector 向量检索、全文检索、RRF 重排与无证据拒答）及 LangGraph 有状态多轮编排、Checkpoint 断点恢复；
3. 扎实掌握 PostgreSQL / InnoDB 事务隔离级别、MVCC 与锁机制，熟悉 Linux I/O 多路复用与 TCP 连接状态机。`

/* ---------- Live Mode (Authenticated -> FastAPI + LangGraph) ---------- */
function ResumeParserPanel({ parsed }: { parsed: ParsedResume | null }) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(!parsed)
  const [text, setText] = useState('')
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const parseMutation = useMutation({
    mutationFn: (resumeText: string) =>
      api<ProfileWithResume>('/profile/resume', {
        method: 'POST',
        body: JSON.stringify({ resume_text: resumeText }),
      }),
    onSuccess: updated => {
      saveTrace('简历结构化解析', updated.resume_parsed_json)
      queryClient.invalidateQueries({ queryKey: ['profile'] })
      setOpen(false)
      setText('')
    },
  })

  const fileMutation = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData()
      form.append('file', file)
      return api<ProfileWithResume>('/profile/resume/file', {
        method: 'POST',
        body: form,
      })
    },
    onSuccess: (updated, file) => {
      saveTrace('简历文件上传解析', {
        filename: file.name,
        tech_stack: updated.resume_parsed_json?.tech_stack?.length ?? 0,
        projects: updated.resume_parsed_json?.projects?.length ?? 0,
      })
      queryClient.invalidateQueries({ queryKey: ['profile'] })
      setOpen(false)
      setText('')
    },
  })

  const isBusy = parseMutation.isPending || fileMutation.isPending
  const activeError = fileMutation.error || parseMutation.error

  function handleFileSelect(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file || isBusy) return
    parseMutation.reset()
    fileMutation.mutate(file)
  }

  function submit(e: FormEvent) {
    e.preventDefault()
    if (text.trim().length >= 10 && !isBusy) {
      fileMutation.reset()
      parseMutation.mutate(text.trim())
    }
  }

  return <section className="panel iv-resume">
    <input
      ref={fileInputRef}
      type="file"
      hidden
      accept=".pdf,.md,.markdown,.txt,application/pdf,text/markdown,text/plain"
      onChange={handleFileSelect}
    />
    <div className="iv-resume-head">
      <h2><FileText size={18} />面试简历快照源</h2>
      <div className="iv-resume-meta">
        <span>
          {parsed
            ? `已解析 ${parsed.tech_stack?.length || 0} 项技术栈 · ${parsed.projects?.length || 0} 段项目经历（开场自动拍快照）`
            : '尚未上传简历（上传后主问题将优先结合你的真实项目经历发问）'}
        </span>
        <button
          type="button"
          className="iv-action"
          disabled={isBusy}
          onClick={() => fileInputRef.current?.click()}
        >
          <Upload size={14} />{fileMutation.isPending ? '正在提取文件…' : '上传 PDF / MD'}
        </button>
        <button type="button" className="iv-action" disabled={isBusy} onClick={() => setOpen(!open)}>
          {open ? '收起编辑' : parsed ? '文本更新' : '粘贴文本'}
        </button>
      </div>
    </div>

    {!open && Boolean(fileMutation.error) && (
      <p role="alert" className="iv-error">{errorText(fileMutation.error)}</p>
    )}

    {parsed && !open && <>
      {parsed.tech_stack?.length > 0 && (
        <div className="iv-tags">
          {parsed.tech_stack.slice(0, 12).map(skill => <span key={skill} className="iv-tag">{skill}</span>)}
        </div>
      )}
      {parsed.projects?.length > 0 && (
        <div className="iv-projects">
          {parsed.projects.slice(0, 3).map(proj => (
            <div key={proj.name}>
              <strong>{proj.name}</strong>
              <span>{proj.summary}</span>
            </div>
          ))}
        </div>
      )}
    </>}

    {open && (
      <form className="iv-resume-form" onSubmit={submit}>
        <textarea
          rows={5}
          maxLength={15000}
          value={text}
          disabled={isBusy}
          onChange={e => setText(e.target.value)}
          placeholder="粘贴你的简历纯文本或 Markdown，或点击右上角直接上传文字版 PDF / .md / .txt 文件（≤5MB）…"
        />
        {Boolean(activeError) && <p role="alert" className="iv-error">{errorText(activeError)}</p>}
        <div className="iv-resume-bar">
          <div className="iv-resume-bar-left">
            <button type="button" className="iv-action" disabled={isBusy} onClick={() => setText(sampleResumeText)}>
              填入示例简历体验
            </button>
            <button type="button" className="iv-action" disabled={isBusy} onClick={() => fileInputRef.current?.click()}>
              <Upload size={14} />选择本地 PDF / MD 文件
            </button>
          </div>
          <button type="submit" className="btn primary" disabled={text.trim().length < 10 || isBusy}>
            <Sparkles size={15} />{isBusy ? '正在解析简历…' : '解析并存入画像'}
          </button>
        </div>
      </form>
    )}
  </section>
}

function SkillGapPanel({
  defaultRole,
  busyInterview,
  onTargetedStart,
}: {
  defaultRole: string
  busyInterview: boolean
  onTargetedStart: (targetRole: string, focusSubjects: string[]) => void
}) {
  const [open, setOpen] = useState(false)
  const [jdText, setJdText] = useState('')
  const [roleText, setRoleText] = useState(defaultRole)

  useEffect(() => {
    setRoleText(defaultRole)
  }, [defaultRole])

  const gapMutation = useMutation({
    mutationFn: (vars: { job_description: string; target_role: string }) =>
      api<SkillGapReport>('/profile/skill-gap', {
        method: 'POST',
        body: JSON.stringify(vars),
      }),
    onSuccess: report => {
      saveTrace('岗位 JD 差距诊断', {
        target_role: report.target_role,
        match_score: report.match_score,
        gaps: report.skill_gaps.length,
      })
    },
  })

  function submitGap(e: FormEvent) {
    e.preventDefault()
    if (jdText.trim().length < 15 || gapMutation.isPending) return
    gapMutation.mutate({
      job_description: jdText.trim(),
      target_role: roleText.trim() || defaultRole,
    })
  }

  const report = gapMutation.data
  const gapSubjects = report
    ? Array.from(
        new Set(
          report.skill_gaps
            .map(g => g.subject)
            .filter((s): s is string => Boolean(s)),
        ),
      )
    : []

  return <section className="panel iv-gap">
    <div className="iv-resume-head">
      <h2><Target size={18} />目标岗位 JD 技能差距诊断</h2>
      <div className="iv-resume-meta">
        <span>交叉比对岗位 JD、已解析简历与历史掌握度账本，精准识别薄弱考点与深挖方向</span>
        <button type="button" className="iv-action" onClick={() => setOpen(!open)}>
          {open ? '收起诊断' : report ? '查看 / 重新诊断' : '粘贴岗位 JD 诊断'}
        </button>
      </div>
    </div>

    {open && (
      <form className="iv-resume-form" onSubmit={submitGap}>
        <div className="iv-gap-role-row">
          <label htmlFor="iv-gap-role">目标岗位名称</label>
          <input
            id="iv-gap-role"
            type="text"
            maxLength={100}
            value={roleText}
            onChange={e => setRoleText(e.target.value)}
            placeholder="例如：AI Agent 应用开发工程师"
          />
        </div>
        <textarea
          rows={5}
          maxLength={10000}
          value={jdText}
          disabled={gapMutation.isPending}
          onChange={e => setJdText(e.target.value)}
          placeholder="粘贴招聘软件上的目标岗位 JD（岗位职责 + 任职要求，至少 15 个字）…"
        />
        {Boolean(gapMutation.error) && <p role="alert" className="iv-error">{errorText(gapMutation.error)}</p>}
        <div className="iv-resume-bar">
          <button
            type="button"
            className="iv-action"
            disabled={gapMutation.isPending}
            onClick={() => {
              setRoleText('AI Agent 应用开发工程师')
              setJdText(sampleJobDescription)
            }}
          >
            填入示例 Agent 岗位 JD
          </button>
          <button type="submit" className="btn primary" disabled={jdText.trim().length < 15 || gapMutation.isPending}>
            <Target size={15} />{gapMutation.isPending ? '正在对比简历与掌握度…' : '生成技能差距矩阵'}
          </button>
        </div>
      </form>
    )}

    {report && (
      <div className="iv-gap-report">
        <div className="iv-gap-summary">
          <div className="iv-gap-score">
            <strong>{Math.round(report.match_score)}</strong>
            <small>匹配度</small>
          </div>
          <div>
            <strong>{report.target_role} · 能力差距评估</strong>
            <p>{report.summary}</p>
          </div>
          <button
            type="button"
            className="btn primary"
            disabled={busyInterview}
            onClick={() =>
              onTargetedStart(
                report.target_role,
                gapSubjects.length > 0 ? gapSubjects : ['llm_agent', 'database'],
              )
            }
          >
            针对缺口开启模拟面试<ArrowRight size={15} />
          </button>
        </div>

        <div className="iv-gap-cols">
          <div className="iv-gap-box">
            <h3>已具备岗位匹配优势</h3>
            {report.matched_strengths.length > 0 ? (
              <ul>
                {report.matched_strengths.map(item => (
                  <li key={item}><Check size={14} />{item}</li>
                ))}
              </ul>
            ) : (
              <p>建议先在上方上传简历并完成若干知识点练习以积累优势画像。</p>
            )}
          </div>
          <div className="iv-gap-box">
            <h3>预测面试官简历深挖切入点</h3>
            <ul>
              {report.resume_probe_angles.map(angle => (
                <li key={angle} className="probe"><Sparkles size={14} />{angle}</li>
              ))}
            </ul>
          </div>
        </div>

        {report.skill_gaps.length > 0 && (
          <div className="iv-gap-list">
            <h3>待优先补齐的能力缺口（{report.skill_gaps.length} 项）</h3>
            <ul>
              {report.skill_gaps.map(gap => (
                <li key={`${gap.node_code || 'ext'}-${gap.node_name}`}>
                  <div>
                    <div className="iv-gap-item-head">
                      <span className={`iv-gap-prio ${gap.priority}`}>
                        {gap.priority === 'high' ? '高优必补' : '建议强化'}
                      </span>
                      <strong>{gap.node_name}</strong>
                      <span className="iv-tag">
                        {gap.subject ? subjects[gap.subject] || gap.subject : '工程扩展栈'}
                      </span>
                      <small>当前掌握度 {Math.round(gap.current_mastery * 100)}%</small>
                    </div>
                    <p>{gap.suggestion}</p>
                  </div>
                  {gap.node_code && (
                    <Link
                      className="iv-action"
                      to={
                        '/tutor?' +
                        new URLSearchParams({
                          node_code: gap.node_code,
                          question: `结合目标岗位「${report.target_role}」要求，请帮我系统攻克：${gap.node_name}`,
                        })
                      }
                    >
                      <BookOpen size={14} />去导师页攻克
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    )}
  </section>
}

function LiveHistoryPanel({
  sessions,
  open,
}: {
  sessions: PublicSession[]
  open: (id: string) => void
}) {
  const [tab, setTab] = useState('全部')
  const active = sessions.filter(s => s.status !== 'completed')
  const history = sessions.filter(s => s.status === 'completed')
  const groups: Record<string, PublicSession[]> = { 全部: sessions, 进行中: active, 已完成: history }
  const visible = groups[tab]

  return <section className="panel iv-history">
    <div className="iv-history-title">
      <h2><History size={18} />面试记录</h2>
      <div role="group" aria-label="筛选面试记录" className="iv-filters">
        {Object.keys(groups).map(name => (
          <button key={name} aria-pressed={name === tab} onClick={() => setTab(name)}>
            {name} <span>{groups[name].length}</span>
          </button>
        ))}
      </div>
    </div>
    {visible.length === 0 ? (
      <div className="iv-empty">
        <span><MessagesSquare size={24} /></span>
        <div>
          <strong>{tab === '已完成' ? '还没有已结场的面评报告' : tab === '进行中' ? '没有待继续的面试' : '还没有模拟面试记录'}</strong>
          <p>每场面试都会通过 LangGraph Checkpointer 持久化，随时可断点续面或复盘。</p>
        </div>
      </div>
    ) : (
      <ul>
        {visible.map(session => {
          const done = session.status === 'completed'
          const answeredCount = session.turns.filter(t => t.answer !== null).length
          const preview = session.turns[0]?.question || '技术模拟面试'
          const title = preview.length > 32 ? preview.slice(0, 32) + '…' : preview
          return <li key={session.id}>
            <button onClick={() => open(session.id)}>
              <span className="iv-history-icon">{done ? <FileText size={19} /> : <Pause size={18} />}</span>
              <span className="iv-record">
                <strong>{title}</strong>
                <small>已答 {answeredCount} 问 · 共 {session.turns.length} 条记录</small>
              </span>
              <span className="iv-record-info">
                {done ? '已完成结场' : '进行中'} · 第 {Math.min(session.current_turn, session.max_turns)}/{session.max_turns} 考点
              </span>
              <span className="iv-action">{done ? '查看报告' : '继续面试'}<ArrowRight size={15} /></span>
            </button>
          </li>
        })}
      </ul>
    )}
  </section>
}

function LiveLobby({
  sessions,
  resume,
  busy,
  startError,
  onStart,
  onOpen,
}: {
  sessions: PublicSession[]
  resume: ParsedResume | null
  busy: boolean
  startError: unknown
  onStart: (targetRole: string, focusSubjects: string[], maxTurns: number) => void
  onOpen: (id: string) => void
}) {
  const [track, setTrack] = useState(liveTracks[0])
  const [rounds, setRounds] = useState(4)
  const trackIcons = [Waypoints, Database, Cpu]
  const descriptions = [
    '围绕 RAG、LangGraph 编排与数据库核心机制展开深挖',
    '结合高并发业务场景考察数据库、网络协议与系统原理',
    '系统检验操作系统、网络、数据库与数据结构基本功',
  ]

  return <>
    <header className="page-heading">
      <div><h1>模拟面试</h1><p>基于学习画像、简历快照与历史薄弱考点出题，面试官会根据回答漏洞动态追问（追问不占考点轮数）。</p></div>
      <span className="iv-local"><Sparkles size={16} />LangGraph 状态机 · 支持断点恢复</span>
    </header>

    <ResumeParserPanel parsed={resume} />

    <SkillGapPanel
      defaultRole={track.title}
      busyInterview={busy}
      onTargetedStart={(targetRole, focusSubjects) => onStart(targetRole, focusSubjects, rounds)}
    />

    {Boolean(startError) && <StudyFeedback tone="warning">{errorText(startError)}</StudyFeedback>}

    <section className="panel iv-setup">
      <div className="iv-select">
        <fieldset disabled={busy}>
          <legend>目标方向</legend>
          <div className="iv-tracks">
            {liveTracks.map((item, index) => {
              const Icon = trackIcons[index]
              return <label key={item.id} className={'iv-track iv-track-' + item.id}>
                <span><Icon size={20} /></span>
                <span><strong>{item.title}</strong><small>{descriptions[index]}</small></span>
                <input
                  type="radio"
                  name="live-track"
                  value={item.id}
                  checked={track.id === item.id}
                  onChange={() => setTrack(item)}
                />
              </label>
            })}
          </div>
        </fieldset>
        <fieldset disabled={busy}>
          <legend>考察考点数</legend>
          <div className="iv-options">
            {[2, 4, 6].map(n => (
              <button key={n} type="button" aria-pressed={rounds === n} onClick={() => setRounds(n)}>
                {n} 个考点
              </button>
            ))}
          </div>
        </fieldset>
      </div>
      <div className="iv-outline">
        <div className="iv-invite">
          <img src="/mentor.svg" width="64" height="64" alt="" />
          <div><h2>本场规则</h2><p>共考察 {rounds} 个核心考点；回答存在漏洞时每个考点最多动态追问 2 次，结束后同步更新知识掌握度。</p></div>
        </div>
        <ol aria-live="polite">
          {track.outline.map((title, i) => (
            <li key={title}>
              <span>{i + 1}</span>
              <div><small>重点考察域</small><strong>{title}</strong></div>
            </li>
          ))}
        </ol>
        <div className="iv-begin">
          <button
            className="btn primary"
            disabled={busy}
            onClick={() => onStart(track.title, track.subjects, rounds)}
          >
            {busy ? '正在生成首道面试题…' : '开始模拟面试'}<ArrowRight size={17} />
          </button>
          <p>面试进行中隐藏采分点与内部评分，结场后揭晓完整复盘</p>
        </div>
      </div>
    </section>

    <LiveHistoryPanel sessions={sessions} open={onOpen} />
  </>
}

function LiveTranscript({ turns }: { turns: PublicTurn[] }) {
  return <aside className="panel iv-transcript">
    <h2><MessagesSquare size={18} />本场对话记录</h2>
    <ol>
      {turns.map((turn, idx) => {
        const label = `考点 ${turn.turn_index} · ${turn.is_followup ? '深挖追问' : '主问题'}`
        const isCurrent = turn.answer === null && idx === turns.length - 1
        return <li key={`${turn.turn_index}-${idx}`} aria-current={isCurrent ? 'step' : undefined}>
          <span className="iv-count">{turn.answer !== null ? <Check size={14} /> : idx + 1}</span>
          {turn.answer !== null ? (
            <details>
              <summary>{label}<ChevronDown size={15} /></summary>
              <strong>{turn.question}</strong>
              <p>{turn.answer}</p>
            </details>
          ) : (
            <span>{label}（待作答）</span>
          )}
        </li>
      })}
    </ol>
  </aside>
}

function LiveRoom({
  session,
  busy,
  streamStage,
  streamingQuestion,
  error,
  onAnswer,
  onFinishEarly,
  onClose,
}: {
  session: PublicSession
  busy: boolean
  streamStage: StreamStageEvent | null
  streamingQuestion: string
  error: unknown
  onAnswer: (answer: string) => void
  onFinishEarly: () => void
  onClose: () => void
}) {
  const pendingTurn = [...session.turns].reverse().find(t => t.answer === null) ?? session.turns[session.turns.length - 1]
  const draftKey = `csm.iv.draft.${session.id}.${session.turns.length}`
  const [draft, setDraft] = useState(() => localStorage.getItem(draftKey) || '')

  useEffect(() => {
    setDraft(localStorage.getItem(draftKey) || '')
  }, [draftKey])

  function updateDraft(val: string) {
    setDraft(val)
    try { localStorage.setItem(draftKey, val) } catch { /* ignore quota errors */ }
  }

  function submit() {
    const trimmed = draft.trim()
    if (!trimmed || busy) return
    onAnswer(trimmed)
  }

  const displayFollowup =
    streamStage?.node === 'streaming_question' && typeof streamStage.is_followup === 'boolean'
      ? streamStage.is_followup
      : Boolean(pendingTurn?.is_followup)
  const displayTurnIdx =
    streamStage?.node === 'streaming_question' && streamStage.turn_index
      ? streamStage.turn_index
      : (pendingTurn?.turn_index ?? session.current_turn)
  const displayQuestion = streamingQuestion || pendingTurn?.question || ''

  return <>
    <header className="page-heading">
      <div><h1>模拟面试进行中</h1><p>当前第 {session.current_turn} / {session.max_turns} 个考点 · 文字 / 语音作答</p></div>
      <div className="iv-room-head-actions">
        <button type="button" className="btn" disabled={busy} onClick={onFinishEarly}>
          提前交卷并看报告
        </button>
        <button type="button" className="btn" disabled={busy} onClick={onClose}>
          <Pause size={15} />暂停返回
        </button>
      </div>
    </header>

    {Boolean(error) && <StudyFeedback tone="warning">{errorText(error)}</StudyFeedback>}

    <div className="iv-room-layout">
      <section className="panel iv-room">
        <div className="iv-now">
          <span>考点 {session.current_turn} / {session.max_turns}</span>
          <div>
            {Array.from({ length: session.max_turns }, (_, i) => (
              <i
                key={i}
                className={i + 1 < session.current_turn ? 'done' : i + 1 === session.current_turn ? 'active' : ''}
              />
            ))}
          </div>
        </div>

        {streamStage && (
          <div className="iv-stage-bar" role="status" aria-live="polite">
            <LoaderCircle size={15} className="iv-voice-spin" />
            <span className="iv-stage-node">{streamStage.node}</span>
            <span>{streamStage.label}</span>
          </div>
        )}

        {displayQuestion && (
          <div aria-live="polite" aria-atomic="true">
            <div className="iv-asked-by">
              <img src="/mentor.svg" width="46" height="46" alt="" />
              <strong>技术面试官</strong>
              <span className={displayFollowup ? 'followup' : ''}>
                {displayFollowup ? '深挖追问 · 不占轮数' : `考点 ${displayTurnIdx} · 主问题`}
              </span>
            </div>
            <h2>{displayQuestion}</h2>
          </div>
        )}

        <form onSubmit={e => { e.preventDefault(); submit() }}>
          <div className="iv-answer-head">
            <label htmlFor="iv-live-answer">你的回答 <span>{draft.length} / 4000</span></label>
            <VoiceAnswerControl
              disabled={busy}
              questionHint={displayQuestion}
              onTranscribed={recognized => {
                const prefix = draft.trimEnd()
                const merged = (prefix ? `${prefix}\n${recognized}` : recognized).slice(0, 4000)
                updateDraft(merged)
              }}
            />
          </div>
          <textarea
            id="iv-live-answer"
            rows={7}
            value={draft}
            disabled={busy}
            maxLength={4000}
            onChange={e => updateDraft(e.target.value)}
            onKeyDown={e => {
              if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) {
                e.preventDefault()
                submit()
              }
            }}
            placeholder="建议先给出核心结论，再展开底层机制、权衡依据与实际工程边界…"
          />
          <div className="iv-submit">
            <div>
              <small><CircleCheck size={14} />进度由 LangGraph Checkpointer 持久化</small>
              <small>Ctrl / ⌘ + Enter 快捷提交</small>
            </div>
            <button type="submit" className="btn primary" disabled={!draft.trim() || busy}>
              {busy ? '面试官评估与思考中…' : '提交回答'}<Send size={15} />
            </button>
          </div>
        </form>
      </section>
      <LiveTranscript turns={session.turns} />
    </div>
  </>
}

function LiveReportView({
  sessionId,
  onClose,
  onNewInterview,
}: {
  sessionId: string
  onClose: () => void
  onNewInterview: () => void
}) {
  const reviewKey = `csm.iv.reviewed.${sessionId}`
  const [reviewed, setReviewed] = useState<string[]>(() => readReviewedSet(reviewKey))

  const reportQuery = useQuery({
    queryKey: ['interview-report', sessionId],
    queryFn: () => api<InterviewReport>(`/interviews/${sessionId}/report`),
  })

  function toggleReviewed(title: string) {
    setReviewed(prev => {
      const next = prev.includes(title) ? prev.filter(x => x !== title) : [...prev, title]
      try { localStorage.setItem(reviewKey, JSON.stringify(next)) } catch { /* ignore */ }
      return next
    })
  }

  if (reportQuery.isPending) {
    return <section className="panel ac-loading">正在加载面评复盘报告…</section>
  }
  if (reportQuery.error || !reportQuery.data) {
    return <StudyFeedback tone="warning">
      <p>{errorText(reportQuery.error)}</p>
      <button type="button" className="btn" onClick={() => reportQuery.refetch()}>重试</button>
    </StudyFeedback>
  }

  const data = reportQuery.data
  const overall = data.report.overall_score
  const displayScore = overall === null ? 0 : Math.round(overall)
  const tasks = data.report.review_tasks

  return <>
    <header className="page-heading">
      <div>
        <h1>面评复盘报告</h1>
        <p>{data.target_role} · {dateFormat.format(new Date(data.completed_at))} · 共 {data.turns.length} 次问答记录</p>
      </div>
      <div className="iv-report-actions">
        <button className="btn" onClick={onClose}><ArrowLeft size={15} />返回大厅</button>
        <button className="btn primary" onClick={onNewInterview}><RotateCcw size={15} />开启新面试</button>
      </div>
    </header>

    <div className="iv-report-layout">
      <section className="panel iv-results">
        <h2>综合面评得分</h2>
        <div className="iv-chart">
          <svg viewBox="0 0 120 120" aria-hidden="true">
            <circle cx="60" cy="60" r="53" />
            <circle cx="60" cy="60" r="53" pathLength={100} strokeDasharray={`${displayScore} 100`} />
          </svg>
          <span>{overall === null ? '—' : displayScore}{overall !== null && <small>分</small>}</span>
        </div>
        {data.report.dimension_scores.map(dim => {
          const val = Math.round(dim.score)
          return (
            <div className="iv-dimension" key={dim.name}>
              <span>{dim.name}</span>
              <progress value={val} max={100} aria-label={dim.name} />
              <b>{val}</b>
            </div>
          )
        })}
        <p>{data.report.summary}</p>
      </section>

      <section className="panel iv-review">
        <div className="iv-review-title">
          <h2><ClipboardCheck size={19} />针对性复习清单</h2>
          {tasks.length > 0 && (
            <span>已完成 {tasks.filter(t => reviewed.includes(t.title)).length} / {tasks.length}</span>
          )}
        </div>
        {tasks.length > 0 ? (
          <ul>
            {tasks.map(task => (
              <li key={task.title}>
                <label>
                  <input
                    type="checkbox"
                    checked={reviewed.includes(task.title)}
                    onChange={() => toggleReviewed(task.title)}
                  />
                  <span>
                    <strong>{task.title}</strong>
                    <p>{task.suggestion}</p>
                  </span>
                </label>
                {task.node_code && (
                  <Link
                    className="iv-action"
                    to={
                      '/tutor?' +
                      new URLSearchParams({
                        node_code: task.node_code,
                        question: `请帮我深入复习：${task.title}（${task.suggestion}）`,
                      })
                    }
                  >
                    <BookOpen size={14} />去复习
                  </Link>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <div className="iv-complete">
            <CircleCheck size={28} />
            {overall === null ? '本场尚未作答即提前结束，暂无待复习项。' : '表现优秀，本场考察要点均已扎实掌握！'}
          </div>
        )}
      </section>
    </div>

    <section className="panel iv-detail">
      <h2>逐问采分点与面试官内部诊断</h2>
      {data.turns.map((turn, i) => {
        const ev = turn.evaluation
        const topicName = turn.node_name || `考点 ${turn.turn_index}`
        const kind = turn.is_followup ? '深挖追问' : '主问题'
        return <details key={`${turn.turn_index}-${i}`} open={i === 0}>
          <summary>
            <span className="iv-count">{i + 1}</span>
            <span>
              <small>{topicName} · {kind} · 难度 L{turn.difficulty}</small>
              <strong>{turn.question}</strong>
            </span>
            <span className="iv-coverage">
              {ev ? `${Math.round(ev.score)} 分 · 命中 ${ev.matched_points.length}/${turn.scoring_rubric.length}` : '未作答'}
            </span>
            <ChevronDown size={16} />
          </summary>
          <div className="iv-analysis">
            <div>
              <h3>你的回答</h3>
              <p>{turn.answer ?? '（本轮提前结束未作答）'}</p>
              {ev && <p className="iv-feedback-box"><strong>面试官点评：</strong>{ev.feedback}</p>}
            </div>
            <div>
              <h3>采分点与误区核对</h3>
              {ev ? (
                <ul>
                  {ev.matched_points.map(pt => <li key={pt}><Check size={15} />已命中 · {pt}</li>)}
                  {ev.missing_points.map(pt => <li className="miss" key={pt}><Plus size={15} />待补齐 · {pt}</li>)}
                  {ev.misconceptions.map(err => <li className="err" key={err}><CircleAlert size={15} />认知误区 · {err}</li>)}
                </ul>
              ) : (
                <ul>
                  {turn.scoring_rubric.map(pt => <li className="miss" key={pt}><Plus size={15} />本题采分点 · {pt}</li>)}
                </ul>
              )}
            </div>
          </div>
        </details>
      })}
    </section>
  </>
}

function LiveInterviewWorkspace() {
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const selectedId = params.get('session')

  const profileQuery = useQuery({
    queryKey: ['profile'],
    queryFn: () => api<{ profile: ProfileWithResume }>('/profile'),
  })

  const listQuery = useQuery({
    queryKey: ['interviews'],
    queryFn: () => api<PublicSession[]>('/interviews'),
  })

  const sessionQuery = useQuery({
    queryKey: ['interview', selectedId],
    enabled: Boolean(selectedId),
    queryFn: () => api<PublicSession>(`/interviews/${selectedId}`),
  })

  const startMutation = useMutation({
    mutationFn: (vars: { target_role: string; focus_subjects: string[]; max_turns: number }) =>
      api<PublicSession>('/interviews', {
        method: 'POST',
        body: JSON.stringify(vars),
      }),
    onSuccess: created => {
      saveTrace('开启模拟面试', {
        interview_id: created.id,
        status: created.status,
        progress: `1 / ${created.max_turns}`,
        action: 'next_question -> wait_for_answer',
      })
      queryClient.setQueryData(['interview', created.id], created)
      queryClient.invalidateQueries({ queryKey: ['interviews'] })
      setParams({ session: created.id })
    },
  })

  const [streamStage, setStreamStage] = useState<StreamStageEvent | null>(null)
  const [streamingQuestion, setStreamingQuestion] = useState('')

  const answerMutation = useMutation({
    mutationFn: async ({ id, answer }: { id: string; answer: string }) => {
      setStreamStage({ node: 'evaluate_answer', label: '正在提交并启动隐式评估…' })
      setStreamingQuestion('')
      return streamInterviewAnswer(id, answer, {
        onStage: stage => {
          setStreamStage(stage)
          if (stage.node === 'streaming_question') setStreamingQuestion('')
        },
        onToken: chunk => setStreamingQuestion(prev => prev + chunk),
      })
    },
    onSuccess: ({ session: updated, nodes }) => {
      setStreamStage(null)
      setStreamingQuestion('')
      saveTrace('流式提交面试回答', {
        interview_id: updated.id,
        status: updated.status,
        progress: `${updated.current_turn} / ${updated.max_turns}`,
        action: nodes.length ? nodes.join(' -> ') : 'evaluate_answer',
      })
      queryClient.setQueryData(['interview', updated.id], updated)
      queryClient.invalidateQueries({ queryKey: ['interviews'] })
      if (updated.status === 'completed') {
        queryClient.invalidateQueries({ queryKey: ['mastery'] })
        queryClient.invalidateQueries({ queryKey: ['profile'] })
      }
    },
    onError: () => {
      setStreamStage(null)
      setStreamingQuestion('')
    },
  })

  const finishMutation = useMutation({
    mutationFn: (id: string) =>
      api<InterviewReport>(`/interviews/${id}/finish`, { method: 'POST' }),
    onSuccess: report => {
      saveTrace('提前结束面试', {
        interview_id: report.id,
        status: report.status,
        progress: '提前交卷',
        action: 'wait_for_answer -> generate_report',
      })
      queryClient.setQueryData(['interview-report', report.id], report)
      queryClient.invalidateQueries({ queryKey: ['interview', report.id] })
      queryClient.invalidateQueries({ queryKey: ['interviews'] })
      queryClient.invalidateQueries({ queryKey: ['mastery'] })
      queryClient.invalidateQueries({ queryKey: ['profile'] })
    },
  })

  const activeSession = sessionQuery.data ?? listQuery.data?.find(s => s.id === selectedId)
  const isCompleted = activeSession?.status === 'completed'

  useEffect(() => {
    window.scrollTo(0, 0)
  }, [selectedId, isCompleted])

  return <div className="iv-page">
    {!selectedId && (
      <LiveLobby
        sessions={listQuery.data ?? []}
        resume={profileQuery.data?.profile.resume_parsed_json ?? null}
        busy={startMutation.isPending}
        startError={startMutation.error}
        onStart={(target_role, focus_subjects, max_turns) =>
          startMutation.mutate({ target_role, focus_subjects, max_turns })
        }
        onOpen={id => {
          answerMutation.reset()
          finishMutation.reset()
          setParams({ session: id })
        }}
      />
    )}

    {selectedId && sessionQuery.isPending && !activeSession && (
      <section className="panel ac-loading">正在恢复面试会话断点…</section>
    )}

    {selectedId && sessionQuery.error && !activeSession && (
      <StudyFeedback tone="warning">
        <p>{errorText(sessionQuery.error)}</p>
        <button type="button" className="btn" onClick={() => setParams({})}>返回面试大厅</button>
      </StudyFeedback>
    )}

    {selectedId && activeSession && !isCompleted && (
      <LiveRoom
        session={activeSession}
        busy={answerMutation.isPending || finishMutation.isPending}
        streamStage={streamStage}
        streamingQuestion={streamingQuestion}
        error={answerMutation.error || finishMutation.error}
        onAnswer={answer => answerMutation.mutate({ id: activeSession.id, answer })}
        onFinishEarly={() => finishMutation.mutate(activeSession.id)}
        onClose={() => setParams({})}
      />
    )}

    {selectedId && activeSession && isCompleted && (
      <LiveReportView
        sessionId={activeSession.id}
        onClose={() => setParams({})}
        onNewInterview={() => setParams({})}
      />
    )}
  </div>
}

/* ---------- Demo Mode (Unauthenticated Local Experience) ---------- */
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

type LobbyProps = {
  sessions: Session[]
  start: (track: string, rounds: number) => void
  open: (id: string) => void
}

const directions = [
  { icon: Waypoints, description: '从技术问答助手聊到工作流设计' },
  { icon: Database, description: '结合业务场景分析查询与网络性能' },
  { icon: Cpu, description: '解释网络协议与系统底层机制' },
]

function HistoryPanel({ sessions, open }: Pick<LobbyProps, 'sessions' | 'open'>) {
  const [tab, setTab] = useState('全部')
  const active = sessions.filter(s => s.answers.length < s.rounds)
  const history = sessions.filter(s => s.answers.length === s.rounds)
  const groups: Record<string, Session[]> = { 全部: sessions, 进行中: active, 已完成: history }
  const visible = groups[tab]
  return <section className="panel iv-history">
    <div className="iv-history-title">
      <h2><History size={18} />面试记录</h2>
      <div role="group" aria-label="筛选面试记录" className="iv-filters">
        {Object.keys(groups).map(name =>
          <button key={name} aria-pressed={name === tab} onClick={() => setTab(name)}>{name} <span>{groups[name].length}</span></button>)}
      </div>
    </div>
    {visible.length === 0 ?
      <div className="iv-empty">
        <span><MessagesSquare size={24} /></span>
        <div>
          <strong>{tab === '已完成' ? '还没有面评报告' : tab === '进行中' ? '没有待继续的面试' : '还没有面试记录'}</strong>
          <p>{tab === '已完成' ? '完成所有轮次即可查看逐题反馈。' : '开始后，可以在这里继续作答或查看报告。'}</p>
        </div>
      </div>
      : <ul>{visible.map(session => {
        const done = session.answers.length === session.rounds
        const current = done ? '' : roundFor(session, session.answers.length).title
        return <li key={session.id}>
          <button onClick={() => open(session.id)}>
            <span className="iv-history-icon">{done ? <FileText size={19} /> : <Pause size={18} />}</span>
            <span className="iv-record">
              <strong>{trackFor(session).title}</strong>
              <small>{dateFormat.format(session.updated)}</small>
            </span>
            <span className="iv-record-info">{done ? '已完成' : current} · {session.answers.length}/{session.rounds} 轮</span>
            <span className="iv-action">{done ? '查看报告' : '继续面试'}<ArrowRight size={15} /></span>
          </button>
        </li>
      })}</ul>}
  </section>
}

function Lobby({ sessions, start, open }: LobbyProps) {
  const [track, setTrack] = useState(tracks[0])
  const [rounds, setRounds] = useState(4)
  const outline = interviewOutline(track, rounds)
  return <>
    <header className="page-heading">
      <div><h1>模拟面试</h1><p>用文字回答技术问题，面试官会根据你的回答继续追问。</p></div>
      <span className="iv-local"><Laptop size={16} />演示模式 · 登录个人账号后启用动态追问与简历快照</span>
    </header>
    <section className="panel iv-setup">
      <div className="iv-select">
        <fieldset>
          <legend>面试方向</legend>
          <div className="iv-tracks">
            {tracks.map((item, index) => {
              const { icon: Icon, description } = directions[index]
              return <label key={item.id} className={'iv-track iv-track-' + item.id}>
                <span><Icon size={20} /></span>
                <span><strong>{item.title}</strong><small>{description}</small></span>
                <input type="radio" name="track" value={item.id} checked={track.id === item.id} onChange={() => setTrack(item)} />
              </label>
            })}
          </div>
        </fieldset>
        <fieldset>
          <legend>问答轮数</legend>
          <div className="iv-options">
            {[2, 4, 6].map(n => <button key={n} aria-pressed={rounds === n} onClick={() => setRounds(n)}>{n} 轮</button>)}
          </div>
        </fieldset>
      </div>
      <div className="iv-outline">
        <div className="iv-invite">
          <img src="/mentor.svg" width="64" height="64" alt="" />
          <div><h2>本场安排</h2><p>每个主题各有一道主问题和一道追问。</p></div>
        </div>
        <ol aria-live="polite">{outline.map((title, i) =>
          <li key={title}>
            <span>{i + 1}</span><div><small>第 {i * 2 + 1} – {i * 2 + 2} 轮</small><strong>{title}</strong></div>
          </li>)}
        </ol>
        <div className="iv-begin">
          <button className="btn primary" onClick={() => start(track.id, rounds)}>开始面试<ArrowRight size={17} /></button>
          <p>结束后按关键词核对回答要点</p>
        </div>
      </div>
    </section>
    <HistoryPanel sessions={sessions} open={open} />
  </>
}

function Transcript({ session }: { session: Session }) {
  return <aside className="panel iv-transcript">
    <h2><MessagesSquare size={18} />本场对话</h2>
    <ol>
      {Array.from({ length: session.rounds }, (_, i) => {
        const current = i === session.answers.length
        const round = roundFor(session, i)
        return <li key={i} aria-current={current ? 'step' : undefined}>
          <span className="iv-count">{session.answers[i] ? <Check size={14} /> : i + 1}</span>
          {session.answers[i] ? <details>
            <summary>{round.title} · {round.kind}<ChevronDown size={15} /></summary>
            <strong>{round.question}</strong><p>{session.answers[i]}</p>
          </details> : <span>{round.title} · {round.kind}</span>}
        </li>
      })}
    </ol>
  </aside>
}

type RoomProps = {
  session: Session
  update: (fn: (current: Session) => Session) => void
  close: () => void
  storageWarning: boolean
}

function Room({ session, update, close, storageWarning }: RoomProps) {
  const index = session.answers.length
  const current = roundFor(session, index)
  function answer() {
    const submitted = session.draft.trim()
    if (!submitted) return
    update(s => s.answers.length !== index ? s : { ...s, answers: [...s.answers, submitted], draft: '' })
  }
  return <>
    <header className="page-heading">
      <div><h1>{trackFor(session).title}</h1><p>模拟面试 · 文字作答</p></div>
      <button className="btn" onClick={close}><Pause size={15} />暂停并返回</button>
    </header>
    <div className="iv-room-layout">
      <section className="panel iv-room">
        <div className="iv-now">
          <span>第 {index + 1} / {session.rounds} 轮</span>
          <div>{Array.from({ length: session.rounds }, (_, i) =>
            <i key={i} className={i < index ? 'done' : i === index ? 'active' : ''} />)}</div>
        </div>
        <div aria-live="polite" aria-atomic="true">
          <div className="iv-asked-by">
            <img src="/mentor.svg" width="46" height="46" alt="" />
            <strong>技术面试官</strong><span>{current.kind}</span>
          </div>
          <h2>{current.question}</h2>
        </div>
        <form onSubmit={e => { e.preventDefault(); answer() }}>
          <label htmlFor="iv-answer">你的回答 <span>{session.draft.length} / 4000</span></label>
          <textarea id="iv-answer" rows={7} value={session.draft} maxLength={4000}
            onChange={e => {
              const value = e.target.value
              update(s => s.answers.length === index ? { ...s, draft: value } : s)
            }}
            onKeyDown={e => {
              if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) {
                e.preventDefault()
                answer()
              }
            }}
            placeholder="试着先说结论，再用原理或例子展开解释…" />
          <div className="iv-submit">
            <div>{!storageWarning && <small><CircleCheck size={14} />草稿自动保存在本机</small>}<small>Ctrl / ⌘ + Enter 提交</small></div>
            <button type="submit" className="btn primary" disabled={!session.draft.trim()}>
              {index + 1 === session.rounds ? '结束并查看报告' : '提交并继续'}<Send size={15} />
            </button>
          </div>
        </form>
      </section>
      <Transcript session={session} />
    </div>
  </>
}

type ReportProps = {
  session: Session
  toggleReview: (node: string) => void
  close: () => void
  restart: () => void
}

function Report({ session, toggleReview, close, restart }: ReportProps) {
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
  const score = percent(rounds)
  return <>
    <header className="page-heading">
      <div><h1>面评报告</h1><p>{trackFor(session).title} · {dateFormat.format(session.updated)} · {session.rounds} 轮</p></div>
      <div className="iv-report-actions">
        <button className="btn" onClick={close}><ArrowLeft size={15} />返回面试</button>
        <button className="btn primary" onClick={restart}><RotateCcw size={15} />再练一次</button>
      </div>
    </header>
    <div className="iv-report-layout">
      <section className="panel iv-results">
        <h2>回答要点覆盖率</h2>
        <div className="iv-chart">
          <svg viewBox="0 0 120 120" aria-hidden="true">
            <circle cx="60" cy="60" r="53" />
            <circle cx="60" cy="60" r="53" pathLength={100} strokeDasharray={score + ' 100'} />
          </svg>
          <span>{score}<small>%</small></span>
        </div>
        {['主题提问', '延伸追问'].map((name, index) => {
          const value = percent(rounds.filter((_, i) => i % 2 === index))
          return <div className="iv-dimension" key={name}><span>{name}</span><progress value={value} max={100} aria-label={name} /><b>{value}%</b></div>
        })}
        <p>根据本地题库关键词统计，供复盘参考。</p>
      </section>
      <section className="panel iv-review">
        <div className="iv-review-title">
          <h2><ClipboardCheck size={19} />复习清单</h2>
          {reviewItems.length > 0 && <span>已复习 {reviewItems.filter(i => session.reviewed.includes(i.node)).length} / {reviewItems.length}</span>}
        </div>
        {reviewItems.length ? <ul>{reviewItems.map(item => <li key={item.node}>
          <label>
            <input type="checkbox" checked={session.reviewed.includes(item.node)} aria-label={'标记已复习' + item.title} onChange={() => toggleReview(item.node)} />
            <span><strong>{item.title}</strong><p>{item.missing.join('、')}</p></span>
          </label>
          <Link className="iv-action" to={'/tutor?' + new URLSearchParams({ node_code: item.node, question: '请帮我复习' + item.missing.join('、') })}>
            <BookOpen size={14} />去复习
          </Link>
        </li>)}</ul> : <div className="iv-complete"><CircleCheck size={28} />本场所有预设要点都已覆盖。</div>}
      </section>
    </div>
    <section className="panel iv-detail">
      <h2>逐轮复盘</h2>
      {rounds.map((r, i) => <details key={i}>
        <summary>
          <span className="iv-count">{i + 1}</span>
          <span><small>{r.title} · {r.kind}</small><strong>{r.question}</strong></span>
          <span className="iv-coverage">{r.hit.length}/{r.criteria.length} 个要点</span>
          <ChevronDown size={16} />
        </summary>
        <div className="iv-analysis">
          <div><h3>你的回答</h3><p>{r.answer}</p></div>
          <div><h3>要点核对</h3><ul>
            {r.hit.map(label => <li key={label}><Check size={15} />已覆盖 · {label}</li>)}
            {r.missing.map(label => <li className="miss" key={label}><Plus size={15} />待补充 · {label}</li>)}
          </ul></div>
        </div>
      </details>)}
    </section>
  </>
}

function PersonalRoom({ storageKey }: { storageKey: string }) {
  const [sessions, setSessions] = useState(() => readSessions(storageKey))
  const [storageWarning, setStorageWarning] = useState(false)
  const [params, setParams] = useSearchParams()
  const selected = params.get('session')
  const active = sessions.find(s => s.id === selected)
  const finished = !!active && active.answers.length === active.rounds
  useEffect(() => { window.scrollTo(0, 0) }, [selected, finished])
  useEffect(() => {
    const sync = (event: StorageEvent) => { if (event.key === storageKey || event.key === null) setSessions(readSessions(storageKey)) }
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
  function toggleReview(node: string) {
    update(session => ({
      ...session,
      reviewed: session.reviewed.includes(node)
        ? session.reviewed.filter(item => item !== node)
        : [...session.reviewed, node],
    }))
  }
  return <div className="iv-page">
    {storageWarning && <p className="iv-error" role="alert">浏览器未能保存面试记录，请保持页面打开以继续本次练习。</p>}
    {selected && !active && <p className="iv-error" role="status">当前浏览器中没有这场面试的记录。</p>}
    {!active && <Lobby sessions={[...sessions].sort((a, b) => b.updated - a.updated)} start={start} open={id => setParams({ session: id })} />}
    {active && !finished && <Room storageWarning={storageWarning} session={active} update={update} close={close} />}
    {active && finished && <Report session={active} close={close} restart={() => start(active.track, active.rounds)} toggleReview={toggleReview} />}
  </div>
}

export default function Interview() {
  const { demo, token, user } = useSession()
  if (!demo && token) {
    return <LiveInterviewWorkspace key={user?.id || 'live'} />
  }
  const storageKey = 'csm.interviews.v1.' + (user?.id || 'demo')
  return <PersonalRoom key={storageKey} storageKey={storageKey} />
}
