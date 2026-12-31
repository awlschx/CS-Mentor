import { QueryClient } from '@tanstack/react-query'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export const subjects: Record<string, string> = {
  llm_agent: 'LLM & Agent', database: '数据库', os: '操作系统', network: '计算机网络', dsa: '数据结构与算法',
}

export const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, retry: false, refetchOnWindowFocus: true }, mutations: { retry: false } },
})

export interface User { id: string; username: string; email: string }
interface Session {
  token: string | null
  user: User | null
  demo: boolean
  login: (token: string, user: User) => void
  logout: () => void
  enterDemo: () => void
}

export const useSession = create<Session>()(persist(set => ({
  token: null, user: null, demo: true,
  login: (token, user) => { clearWorkspace(); set({ token, user, demo: false }) },
  logout: () => { clearWorkspace(); set({ token: null, user: null, demo: false }) },
  enterDemo: () => { clearWorkspace(); set({ token: null, user: null, demo: true }) },
}), { name: 'csm.session' }))

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}

export async function apiResponse(path: string, options: RequestInit = {}) {
  const { token } = useSession.getState()
  const headers = new Headers(options.headers)
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) headers.set('Authorization', 'Bearer ' + token)
  let response: Response
  try {
    response = await fetch('/api/v1' + path, { ...options, headers })
  } catch (error) {
    if (options.signal?.aborted) throw error
    throw new ApiError(0, '连接失败，请检查网络和 FastAPI 服务。')
  }
  if (response.ok) return response
  if (response.status === 401 && token && useSession.getState().token === token && !path.startsWith('/auth/login')) {
    const from = location.pathname + location.search
    useSession.getState().logout()
    location.replace('/login?from=' + encodeURIComponent(from))
  }
  const body = await response.json().catch(() => null)
  let detail = typeof body?.detail === 'string' ? body.detail : ''
  if (Array.isArray(body?.detail)) detail = body.detail.map((entry: { msg: string }) => entry.msg).join('，')
  throw new ApiError(response.status, detail || (response.status >= 500 ? '服务暂时不可用，请检查后端连接后重试。' : '请求未完成（HTTP ' + response.status + '）'))
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  return (await apiResponse(path, options)).json() as Promise<T>
}

interface Trace { title: string; data: unknown; time: string }
export const useTrace = create<{ recent: Trace[] }>(() => ({ recent: [] }))
export function saveTrace(title: string, data: unknown) {
  useTrace.setState(({ recent }) => ({ recent: [{ title, data, time: new Date().toISOString() }, ...recent].slice(0, 10) }))
}
function clearWorkspace() {
  queryClient.clear()
  useTrace.setState({ recent: [] })
}

export const initialMastery: Record<string, number> = {
  'llm_agent.root': 0.88, 'llm_agent.rag.hybrid_search': 0.66,
  'database.index.btree': 0.86, 'database.tx.mvcc_locks': 0.36,
  'os.root': 0.63, 'os.memory.virtual_memory': 0.55,
  'dsa.hash_table': 0.9, 'dsa.tree_graph': 0.7,
  'network.root': 0.72, 'network.tcp.handshake_wave': 0.46,
}
export interface MasteryRecord {
  knowledge_node_id: string
  mastery_score: number
  confidence: number
  practice_count: number
  common_misconceptions: string[]
  last_practiced_at: string | null
  next_review_at: string | null
}
interface DemoProgress {
  completed: string[]
  mastery: Record<string, number>
  reviews: Record<string, { due: string; misconceptions: string[] }>
  complete: (code: string) => void
  setMastery: (code: string, value: number) => void
  recordReview: (code: string, score: number, misconceptions: string[]) => void
}

export const useDemoProgress = create<DemoProgress>()(persist(set => ({
  completed: [], mastery: initialMastery,
  reviews: {
    'database.tx.mvcc_locks': { due: '2020-01-01', misconceptions: ['混淆快照读与当前读的可见性规则'] },
    'network.tcp.handshake_wave': { due: '2020-01-01', misconceptions: ['混淆 TIME_WAIT 与 CLOSE_WAIT 的触发条件'] },
    'os.memory.virtual_memory': { due: '2020-01-01', misconceptions: ['将 TLB 未命中等同于缺页中断'] },
  },
  complete: code => set(state => ({ completed: Array.from(new Set([...state.completed, code])) })),
  setMastery: (code, value) => set(state => ({ mastery: { ...state.mastery, [code]: value } })),
  recordReview: (code, score, misconceptions) => set(state => ({
    reviews: { ...state.reviews, [code]: {
      due: new Date(Date.now() + (score >= 85 ? 7 : score >= 60 ? 3 : 1) * 86400000).toISOString(),
      misconceptions: Array.from(new Set([...(state.reviews[code]?.misconceptions ?? []), ...misconceptions])),
    } },
  })),
}), { name: 'csm.demo.progress' }))
