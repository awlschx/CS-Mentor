import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, BookOpen, BriefcaseBusiness, Check, CheckCircle2, Clock3, Code2, Eye, EyeOff, Fingerprint, GraduationCap, LogIn, LogOut, SlidersHorizontal, UserRound } from 'lucide-react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { api, subjects, useSession } from '../lib'
import './account-interview.css'

type Profile = {
  target_role: string
  target_level: string
  weekly_hours: number
  learning_goal: string | null
  focus_subjects: string[]
  weakness_summary: string | null
  preferences: Record<string, unknown>
}
type ProfileResponse = { profile: Profile }
type LoginResponse = { access_token: string; user: { id: string; username: string; email: string } }

const roles = ['Agent 开发工程师', 'AI 应用工程师', '后端开发工程师']
const stages = ['实习准备', '校园招聘', '社会招聘']
const steps = ['求职方向', '学习节奏', '重点学科']
const demoKey = 'csm.demo.profile'
const defaultProfile: Profile = {
  target_role: roles[0], target_level: stages[1], weekly_hours: 12,
  learning_goal: '', focus_subjects: ['llm_agent', 'database'], weakness_summary: '', preferences: {},
}

function getDemoProfile(): Profile {
  try {
    const item = JSON.parse(localStorage.getItem(demoKey) || 'null')
    if (item?.target_role && Array.isArray(item.focus_subjects)) return { ...defaultProfile, ...item }
  } catch { /* A fresh browser starts with the demo profile. */ }
  return defaultProfile
}

function returnPath(value: unknown) {
  return typeof value === 'string' && /^\/(?![\\/])/.test(value) && !/^\/login([?#/]|$)/.test(value) ? value : '/'
}

function Credentials({ destination }: { destination: string }) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [identity, setIdentity] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [visible, setVisible] = useState(false)
  const session = useSession()
  const navigate = useNavigate()
  const register = mode === 'register'
  const auth = useMutation({
    mutationFn: () => api<LoginResponse>(register ? '/auth/register' : '/auth/login', {
      method: 'POST',
      body: JSON.stringify(register
        ? { username: identity.trim(), email: email.trim(), password }
        : { account: identity.trim(), password }),
    }),
    onSuccess: (response) => {
      session.login(response.access_token, response.user)
      navigate(register ? '/account?onboarding=1&from=' + encodeURIComponent(destination) : destination, { replace: true })
    },
  })
  function changeMode(next: 'login' | 'register') {
    setMode(next)
    setPassword('')
    setVisible(false)
    auth.reset()
  }
  return <div className="ac-auth-wrap">
    <section className="panel ac-auth">
      <span className="ai-tile"><Fingerprint size={26} /></span>
      <h1>{register ? '创建学习账号' : '登录学习工作台'}</h1>
      <p className="muted">保存学习画像，继续你的计划与练习。</p>
      <div className="ai-segment" aria-label="账户操作">
        <button type="button" aria-pressed={!register} disabled={auth.isPending} onClick={() => changeMode('login')}>登录</button>
        <button type="button" aria-pressed={register} disabled={auth.isPending} onClick={() => changeMode('register')}>注册</button>
      </div>
      <form className="ac-form" onSubmit={e => { e.preventDefault(); if (!auth.isPending) auth.mutate() }}>
        <label className="field">{register ? '用户名' : '用户名或邮箱'}<input required minLength={2} maxLength={register ? 64 : 255} autoComplete="username" value={identity} onChange={e => setIdentity(e.target.value)} placeholder={register ? '设置用户名' : '输入用户名或注册邮箱'} /></label>
        {register && <label className="field">邮箱<input type="email" required maxLength={255} autoComplete="email" value={email} onChange={e => setEmail(e.target.value)} placeholder="name@example.com" /></label>}
        <label className="field">密码<span className="ac-password">
          <input required type={visible ? 'text' : 'password'} minLength={6} maxLength={register ? 128 : undefined} autoComplete={register ? 'new-password' : 'current-password'} value={password} onChange={e => setPassword(e.target.value)} placeholder={register ? '设置至少 6 位的密码' : '输入密码'} />
          <button type="button" className="ai-icon" onClick={() => setVisible(!visible)} aria-label={visible ? '隐藏密码' : '显示密码'}>{visible ? <EyeOff size={17} /> : <Eye size={17} />}</button>
        </span></label>
        {auth.error && <p role="alert" className="ai-error">{auth.error.message}</p>}
        <button className="btn primary" disabled={auth.isPending}>{auth.isPending ? '正在连接…' : register ? '创建账号并设置画像' : '登录'}<ArrowRight size={16} /></button>
      </form>
      <button className="ac-demo" type="button" disabled={auth.isPending} onClick={() => { session.enterDemo(); navigate(destination, { replace: true }) }}>进入演示工作台 <ArrowRight size={14} /></button>
    </section>
  </div>
}

function ProfileEditor({ initial, onboarding, destination, onDemoSave }: { initial: Profile; onboarding: boolean; destination: string; onDemoSave: (profile: Profile) => void }) {
  const { demo } = useSession()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [profile, setProfile] = useState<Profile>(() => ({ ...initial }))
  const [step, setStep] = useState(0)
  const [saved, setSaved] = useState(false)
  const [validation, setValidation] = useState('')
  function update<K extends keyof Profile>(key: K, value: Profile[K]) {
    setProfile(old => ({ ...old, [key]: value }))
    setSaved(false)
    setValidation('')
  }
  const save = useMutation({
    mutationFn: async () => {
      const payload = { ...profile, preferences: { ...profile.preferences, onboarding_completed: true } }
      if (demo) { localStorage.setItem(demoKey, JSON.stringify(payload)); return payload }
      return api<Profile>('/profile', { method: 'PATCH', body: JSON.stringify(payload) })
    },
    onSuccess: async (result) => {
      setSaved(true)
      if (demo) onDemoSave(result)
      await queryClient.invalidateQueries({ queryKey: ['profile'] })
      if (onboarding) navigate(destination, { replace: true })
    },
  })
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (save.isPending) return
    if (step < 2) { setStep(step + 1); return }
    if (!profile.focus_subjects.length) { setValidation('请至少选择一个重点学科。'); return }
    save.mutate()
  }
  function selectSubject(key: string) {
    update('focus_subjects', profile.focus_subjects.includes(key) ? profile.focus_subjects.filter(s => s !== key) : [...profile.focus_subjects, key])
  }
  const roleOptions = roles.includes(initial.target_role) ? roles : [...roles, initial.target_role]
  const stageOptions = stages.includes(initial.target_level) ? stages : [...stages, initial.target_level]
  return <section className="panel ac-editor">
    <div className="ai-panel-heading"><span className="ai-tile"><SlidersHorizontal size={20} /></span><div><h2>{onboarding ? '设置学习画像' : '学习偏好设置'}</h2><small className="muted">用于生成你的个性化学习计划</small></div></div>
    <ol className="ac-steps">{steps.map((label, i) => <li key={label}><button type="button" aria-current={step === i ? 'step' : undefined} disabled={onboarding && i > step || save.isPending} onClick={() => setStep(i)}><span>{i < step ? <Check size={13} /> : i + 1}</span>{label}</button></li>)}</ol>
    <form className="ac-form" onSubmit={submit}>
      {step === 0 && <>
        <fieldset className="ac-options"><legend>你希望应聘哪个岗位？</legend>{roleOptions.map((role, i) => {
          const RoleIcon = [Code2, GraduationCap, BriefcaseBusiness][i % 3]
          return <label key={role} className={'ac-choice' + (profile.target_role === role ? ' selected' : '')}><input type="radio" name="role" checked={profile.target_role === role} onChange={() => update('target_role', role)} /><RoleIcon size={20} /><span>{role}</span>{profile.target_role === role && <CheckCircle2 size={17} />}</label>
        })}</fieldset>
        <label className="field">学习目标 <span className="ai-optional">选填</span><textarea value={profile.learning_goal ?? ''} maxLength={1000} onChange={e => update('learning_goal', e.target.value)} rows={3} placeholder="例如，熟练讲解检索增强生成的完整流程" /></label>
      </>}
      {step === 1 && <>
        <fieldset className="ac-options"><legend>目前处于哪个求职阶段？</legend><div className="ac-chips">{stageOptions.map(stage => <button className="ac-chip" type="button" key={stage} aria-pressed={profile.target_level === stage} onClick={() => update('target_level', stage)}>{stage}</button>)}</div></fieldset>
        <label className="ac-range"><span><Clock3 size={17} /> 每周可投入的学时 <strong>{profile.weekly_hours} 小时</strong></span><input type="range" min={1} max={120} value={profile.weekly_hours} onChange={e => update('weekly_hours', Number(e.target.value))} /><small>1 小时<span>120 小时</span></small></label>
      </>}
      {step === 2 && <>
        <fieldset className="ac-options"><legend>希望重点练习哪些学科？</legend><div className="ac-chips">{Object.entries(subjects).map(([key, title]) => <button type="button" className="ac-chip" key={key} aria-pressed={profile.focus_subjects.includes(key)} onClick={() => selectSubject(key)}>{profile.focus_subjects.includes(key) && <Check size={14} />}{title}</button>)}</div></fieldset>
        <label className="field">已知薄弱点 <span className="ai-optional">选填</span><textarea value={profile.weakness_summary ?? ''} maxLength={2000} onChange={e => update('weakness_summary', e.target.value)} rows={4} placeholder="例如，容易混淆可重复读和读已提交" /></label>
      </>}
      {validation && <p role="alert" className="ai-error">{validation}</p>}
      {save.error && <p role="alert" className="ai-error">{save.error.message}</p>}
      {saved && <p className="ai-success" role="status"><CheckCircle2 size={16} />学习画像已保存{demo ? '到此浏览器' : ''}</p>}
      <div className="ai-form-actions">{step > 0 && <button type="button" className="btn" disabled={save.isPending} onClick={() => setStep(step - 1)}><ArrowLeft size={15} />上一步</button>}<button type="submit" className="btn primary" disabled={save.isPending}>{step < 2 ? '下一步' : save.isPending ? '正在保存…' : '保存学习画像'}{step < 2 ? <ArrowRight size={15} /> : <Check size={15} />}</button></div>
    </form>
  </section>
}

export default function Account() {
  const { user, demo, token, logout } = useSession()
  const location = useLocation()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const [demoProfile, setDemoProfile] = useState(getDemoProfile)
  const from = location.state?.from
  const destination = returnPath(params.get('from') || (typeof from === 'object' && from ? (from.pathname || '') + (from.search || '') : from))
  const authPage = location.pathname === '/login' || (!token && !demo)
  const overview = useQuery({
    queryKey: ['profile'],
    queryFn: () => api<ProfileResponse>('/profile'),
    enabled: !authPage && !demo && !!token,
  })
  if (authPage) return <Credentials destination={destination} />
  const data = demo ? demoProfile : overview.data?.profile
  return <div className="ai-page">
    <div className="page-heading"><div><h1>学习画像</h1><p className="muted">管理你的求职方向、学习节奏与重点学科。</p></div></div>
    <div className="ac-profile-layout">
      {data ? <ProfileEditor key={user?.id || 'demo'} initial={data} onboarding={params.get('onboarding') === '1'} destination={destination} onDemoSave={setDemoProfile} />
        : <div className="panel ai-placeholder" role="status">{overview.isError ? <><p>{overview.error.message}</p><button className="btn" onClick={() => overview.refetch()}>重新加载</button></> : '正在读取画像…'}</div>}
      <aside className="panel ac-id-card"><span className="ai-tile"><UserRound size={22} /></span><h2>{user?.username || '演示学习者'}</h2><p className="muted">{demo ? '本地演示账户' : user?.email}</p>
        {data && <ul className="ai-meta"><li><BriefcaseBusiness size={16} /><span>{data.target_role}</span></li><li><Clock3 size={16} /><span>每周 {data.weekly_hours} 小时</span></li><li><BookOpen size={16} /><span>{data.focus_subjects.length} 个重点学科</span></li></ul>}
        {demo ? <Link to="/login" className="btn"><LogIn size={15} />登录个人账户</Link> : <button className="btn" onClick={() => { logout(); navigate('/login', { replace: true }) }}><LogOut size={15} />退出登录</button>}
      </aside>
    </div>
  </div>
}
