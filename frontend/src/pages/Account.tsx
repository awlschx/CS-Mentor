import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft, ArrowRight, BookOpen, BriefcaseBusiness, Check, CircleCheck, Clock3, Eye, EyeOff, KeyRound,
  LogIn, LogOut, Mail, Route, UserRound,
} from 'lucide-react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { api, subjects, useSession, type User } from '../lib'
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
type LoginResponse = { access_token: string; user: User }

const roles = ['Agent 应用工程师', 'AI 应用工程师', '后端开发工程师']
const stages = ['实习准备', '校园招聘', '社会招聘']
const steps = ['求职目标', '学习节奏', '重点学科']
const demoKey = 'csm.demo.profile'
const defaultProfile: Profile = {
  target_role: roles[0], target_level: stages[1], weekly_hours: 10,
  learning_goal: '', focus_subjects: ['llm_agent', 'database'], weakness_summary: '', preferences: {},
}

function getDemoProfile(): Profile {
  try {
    const item = JSON.parse(localStorage.getItem(demoKey) || 'null')
    if (item?.target_role && Array.isArray(item.focus_subjects)) return { ...defaultProfile, ...item }
  } catch { /* Use the example profile when there's no readable record. */ }
  return defaultProfile
}

function returnPath(value: unknown) {
  return typeof value === 'string' && /^\/(?![\\/])/.test(value) && !/^\/login([?#/]|$)/.test(value) ? value : '/'
}

function Credentials({ destination }: { destination: string }) {
  const [register, setRegister] = useState(false)
  const [visible, setVisible] = useState(false)
  const session = useSession()
  const navigate = useNavigate()
  const auth = useMutation({
    mutationFn: (form: FormData) => {
      const identity = String(form.get('identity')).trim()
      const password = form.get('password')
      if (identity.length < 2) throw new Error('用户名至少需要 2 个字符。')
      return api<LoginResponse>(register ? '/auth/register' : '/auth/login', {
        method: 'POST',
        body: JSON.stringify(register
          ? { username: identity, email: String(form.get('email')).trim(), password }
          : { account: identity, password }),
      })
    },
    onSuccess: response => {
      session.login(response.access_token, response.user)
      navigate(register ? '/account?onboarding=1&from=' + encodeURIComponent(destination) : destination, { replace: true })
    },
  })
  function switchMode() {
    setRegister(!register)
    setVisible(false)
    auth.reset()
  }

  return <main className="ac-entry">
    <div className="panel ac-entry-wrap">
      <div className="ac-scenery" aria-hidden="true">
        <Route size={30} />
        <p>准备技术面试，<br />从一份学习计划开始。</p>
        <span>按目标岗位和每周空闲时间安排学习任务。</span>
      </div>
      <section className="ac-auth">
        <h1>{register ? '创建学习账号' : '欢迎回来'}</h1>
        <p>{register ? '已有账号？' : '还没有账号？'}
          <button type="button" className="ac-link" disabled={auth.isPending} onClick={switchMode}>
            {register ? '直接登录' : '立即注册'}
          </button>
        </p>
        <form key={String(register)} onSubmit={e => {
          e.preventDefault()
          if (!auth.isPending) auth.mutate(new FormData(e.currentTarget))
        }}>
          <fieldset disabled={auth.isPending}>
            <label className="field">{register ? '用户名' : '用户名或邮箱'}
              <span className="ac-control"><UserRound size={17} />
                <input name="identity" required minLength={2} maxLength={register ? 64 : 255} autoComplete="username"
                  placeholder={register ? '设置用户名' : '输入用户名或注册邮箱'} />
              </span>
            </label>
            {register && <label className="field">邮箱
              <span className="ac-control"><Mail size={17} />
                <input name="email" type="email" required maxLength={255} autoComplete="email" placeholder="name@example.com" />
              </span>
            </label>}
            <div className="field">
              <label htmlFor="ac-password">密码</label>
              <span className="ac-control"><KeyRound size={17} />
                <input id="ac-password" name="password" type={visible ? 'text' : 'password'} required minLength={6}
                  maxLength={register ? 128 : undefined} autoComplete={register ? 'new-password' : 'current-password'}
                  placeholder={register ? '至少 6 个字符' : '输入密码'} />
                <button type="button" className="icon-btn" onClick={() => setVisible(!visible)} aria-label={visible ? '隐藏密码' : '显示密码'}>
                  {visible ? <EyeOff size={17} /> : <Eye size={17} />}
                </button>
              </span>
            </div>
            {auth.error && <p role="alert" className="ac-error">{auth.error.message}</p>}
            <button className="btn primary">{auth.isPending ? '正在连接…' : register ? '注册并设置画像' : '登录'}<ArrowRight size={16} /></button>
          </fieldset>
        </form>
        <div className="ac-or">或</div>
        <button className="btn" type="button" disabled={auth.isPending} onClick={() => {
          session.enterDemo()
          navigate(destination, { replace: true })
        }}>进入演示模式</button>
      </section>
    </div>
  </main>
}

function Identity({ profile }: { profile: Profile }) {
  const { user, demo, logout } = useSession()
  return <aside className="panel ac-identity">
    <div className="ac-user">
      {demo ? <img src="/avatar.svg" width="58" height="58" alt="" /> :
        <span aria-hidden="true">{Array.from(user?.username || '学习者')[0].toUpperCase()}</span>}
      <div><h2>{demo ? '小林同学' : user?.username}</h2><p>{demo ? '本地演示账号' : user?.email}</p></div>
    </div>
    <dl>
      <div><dt><BriefcaseBusiness size={16} />目标岗位</dt><dd>{profile.target_role}</dd></div>
      <div><dt><Clock3 size={16} />每周学时</dt><dd>{profile.weekly_hours} 小时</dd></div>
      <div><dt><BookOpen size={16} />重点学科</dt><dd>{profile.focus_subjects.length} 门</dd></div>
    </dl>
    {demo ? <Link to="/login" className="btn"><LogIn size={16} />登录个人账号</Link> :
      <button className="btn" onClick={logout}>
        <LogOut size={16} />退出登录
      </button>}
  </aside>
}

type EditorProps = {
  initial: Profile
  onboarding: boolean
  destination: string
  onDemoSave: (profile: Profile) => void
}

function ProfileEditor({ initial, onboarding, destination, onDemoSave }: EditorProps) {
  const { demo } = useSession()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [profile, setProfile] = useState(initial)
  const [step, setStep] = useState(0)
  const [validation, setValidation] = useState('')
  const save = useMutation({
    mutationFn: async () => {
      const payload = { ...profile, preferences: { ...profile.preferences, onboarding_completed: true } }
      if (demo) {
        localStorage.setItem(demoKey, JSON.stringify(payload))
        return payload
      }
      return api<Profile>('/profile', { method: 'PATCH', body: JSON.stringify(payload) })
    },
    onSuccess: async result => {
      setProfile(result)
      if (demo) onDemoSave(result)
      else {
        queryClient.setQueryData<ProfileResponse>(['profile'], previous => previous && { ...previous, profile: result })
        await queryClient.invalidateQueries({ queryKey: ['profile'] })
      }
      if (onboarding) navigate(destination, { replace: true })
    },
  })
  function update<K extends keyof Profile>(key: K, value: Profile[K]) {
    setProfile(old => ({ ...old, [key]: value }))
    setValidation('')
    if (save.isSuccess || save.isError) save.reset()
  }
  const next = onboarding && step + 1 < steps.length
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (save.isPending) return
    if (next) { setStep(step + 1); return }
    if (!profile.focus_subjects.length) { setValidation('请至少选择一个重点学科。'); return }
    save.mutate()
  }

  const roleOptions = [...new Set([...roles, initial.target_role])]
  const stageOptions = [...new Set([...stages, initial.target_level])]
  const dailyMinutes = Math.round(profile.weekly_hours * 60 / 7)
  const focuses = profile.focus_subjects
  return <form className="panel ac-editor" onSubmit={submit}>
    {onboarding && <ol className="ac-steps">
      {steps.map((name, index) => <li key={name}>
        <button type="button" aria-current={step === index ? 'step' : undefined} disabled={index > step || save.isPending}
          onClick={() => { setStep(index); setValidation('') }}>
          <span>{index < step ? <Check size={14} /> : index + 1}</span>{name}
        </button>
      </li>)}
    </ol>}
    <fieldset disabled={save.isPending}>
      {(!onboarding || step === 0) && <section className="ac-section">
        <h2><BriefcaseBusiness size={18} />你想应聘什么岗位？</h2>
        <select aria-label="目标岗位" value={profile.target_role} onChange={e => update('target_role', e.target.value)}>
          {roleOptions.map(role => <option key={role}>{role}</option>)}
        </select>
        <label className="field"><span>学习目标 <small>选填</small></span>
          <textarea value={profile.learning_goal ?? ''} maxLength={1000} onChange={e => update('learning_goal', e.target.value)}
            rows={2} placeholder="例如，能用一个项目讲清楚检索增强生成的完整流程" />
        </label>
      </section>}
      {(!onboarding || step === 1) && <section className="ac-section">
        <h2><Clock3 size={18} />学习节奏</h2>
        <fieldset>
          <legend>求职阶段</legend>
          <div className="ac-choices">{stageOptions.map(stage =>
            <button key={stage} type="button" aria-pressed={profile.target_level === stage} onClick={() => update('target_level', stage)}>{stage}</button>)}
          </div>
        </fieldset>
        <div className="ac-hours">
          <label htmlFor="ac-hours">每周可投入时间 <small>每天约 {dailyMinutes} 分钟</small></label>
          <input id="ac-hours" type="range" min={1} max={120} value={profile.weekly_hours}
            aria-valuetext={profile.weekly_hours + ' 小时'} onChange={e => update('weekly_hours', e.target.valueAsNumber)} />
          <output htmlFor="ac-hours">{profile.weekly_hours} 小时</output>
        </div>
      </section>}
      {(!onboarding || step === 2) && <section className="ac-section">
        <h2 id="ac-focus"><BookOpen size={18} />重点学科 <small>可多选</small></h2>
        <div className="ac-choices" role="group" aria-labelledby="ac-focus">
          {Object.entries(subjects).map(([key, title]) => {
            const selected = focuses.includes(key)
            return <button type="button" key={key} aria-pressed={selected} onClick={() =>
              update('focus_subjects', selected ? focuses.filter(s => s !== key) : [...focuses, key])}>
              {selected && <Check size={14} />}{title}
            </button>
          })}
        </div>
        <label className="field"><span>想补强的知识点 <small>选填</small></span>
          <textarea value={profile.weakness_summary ?? ''} maxLength={2000} onChange={e => update('weakness_summary', e.target.value)}
            rows={2} placeholder="例如，容易混淆可重复读和读已提交" />
        </label>
      </section>}
      {(validation || save.error) && <p role="alert" className="ac-error">{validation || save.error?.message}</p>}
      <div className="ac-actions">
        {save.isSuccess && <span role="status"><CircleCheck size={16} />{demo ? '已保存到当前浏览器' : '学习画像已保存'}</span>}
        {onboarding && step > 0 && <button type="button" className="btn" onClick={() => setStep(step - 1)}><ArrowLeft size={15} />上一步</button>}
        <button type="submit" className="btn primary">
          {next ? '下一步' : save.isPending ? '保存中…' : '保存学习画像'}
          {next ? <ArrowRight size={15} /> : <Check size={15} />}
        </button>
      </div>
    </fieldset>
  </form>
}

export default function Account() {
  const { user, demo, token } = useSession()
  const location = useLocation()
  const [params] = useSearchParams()
  const [demoProfile, setDemoProfile] = useState(getDemoProfile)
  const from = location.state?.from
  const destination = returnPath(params.get('from') || (typeof from === 'object' && from ? (from.pathname || '') + (from.search || '') : from))
  const authPage = /^\/login\/?$/.test(location.pathname) || (!token && !demo)
  const onboarding = params.get('onboarding') === '1'
  const overview = useQuery({
    queryKey: ['profile'],
    queryFn: () => api<ProfileResponse>('/profile'),
    enabled: !authPage && !demo && !!token,
  })
  if (authPage) return <Credentials destination={destination} />
  const profile = demo ? demoProfile : overview.data?.profile
  return <div className={'ac-page' + (onboarding ? ' ac-first' : '')}>
    <header className="page-heading">
      <div>
        <h1>{onboarding ? '设置学习画像' : '学习画像'}</h1>
        <p>{onboarding ? '告诉我你的目标和学习偏好，分三步完成设置。' : '生成下一份学习计划时，会参考这里的设置。'}</p>
      </div>
      {!onboarding && <Link to="/planner" className="btn"><Route size={16} />查看学习计划</Link>}
    </header>
    {profile ? <div className="ac-layout">
      <ProfileEditor key={(user?.id || 'demo') + String(onboarding)} initial={profile} onboarding={onboarding} destination={destination} onDemoSave={setDemoProfile} />
      {!onboarding && <Identity profile={profile} />}
    </div> : <section className="panel ac-loading" role="status">
      {overview.isError ? <><p>{overview.error.message}</p><button className="btn" onClick={() => overview.refetch()}>重新加载</button></> : '正在读取学习画像…'}
    </section>}
  </div>
}
