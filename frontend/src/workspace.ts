import { useQuery } from '@tanstack/react-query'
import { api, ApiError, subjects, useDemoProgress, useSession, type MasteryRecord } from './lib'
import { demoNodes, flattenTree, useDashboardDemoPlan, type PlanRead, type StudyNode } from './pages/planData'

export interface SubjectStat { subject: string; total_nodes: number; practiced_nodes: number; avg_mastery: number }
interface Overview {
  profile: { target_role: string; weekly_hours: number; target_level: string; learning_goal: string | null }
  total_knowledge_nodes: number
  practiced_knowledge_nodes: number
  subject_stats: SubjectStat[]
}
export function planWeek(plan?: PlanRead | null) {
  if (!plan) return 1
  const start = new Date(plan.confirmed_at || plan.created_at).getTime()
  return Math.min(plan.target_weeks, Math.max(1, 1 + Math.floor((Date.now() - start) / 604800000)))
}
export function useWorkspace() {
  const { demo, token } = useSession()
  const enabled = !demo && !!token
  const profileQuery = useQuery({ queryKey: ['profile'], queryFn: () => api<Overview>('/profile'), enabled })
  const planQuery = useQuery({ queryKey: ['plan'], queryFn: async () => {
    try { return await api<PlanRead>('/plans/current') } catch (error) {
      if (error instanceof ApiError && error.status === 404) return null
      throw error
    }
  }, enabled })
  const tree = useQuery({ queryKey: ['tree'], queryFn: () => api<{ tree: StudyNode[] }>('/knowledge/tree'), enabled })
  const ledger = useQuery({ queryKey: ['mastery'], queryFn: () => api<MasteryRecord[]>('/profile/mastery'), enabled })
  const demoPlan = useDashboardDemoPlan()
  const progress = useDemoProgress()
  const profile = profileQuery.data
  const plan = demo ? demoPlan : planQuery.data
  const nodes = demo ? demoNodes : flattenTree(tree.data?.tree || [])
  const stats: SubjectStat[] = demo ? Object.keys(subjects).map(subject => {
    const group = nodes.filter(node => node.subject === subject)
    const scores = group.filter(node => progress.mastery[node.code] !== undefined).map(node => progress.mastery[node.code])
    return { subject, total_nodes: group.length, practiced_nodes: scores.length, avg_mastery: scores.reduce((a, b) => a + b, 0) / (scores.length || 1) }
  }) : profile?.subject_stats || []
  const records: MasteryRecord[] = demo ? Object.entries(progress.mastery).map(([code, value]) => ({
    knowledge_node_id: code, mastery_score: value, practice_count: 1, confidence: 0.5,
    last_practiced_at: null, next_review_at: progress.reviews[code]?.due ?? null,
    common_misconceptions: progress.reviews[code]?.misconceptions ?? [],
  })) : ledger.data || []
  const week = planWeek(plan)
  const thisWeek = plan?.items.filter(item => item.week_number === week) || []
  const complete = thisWeek.filter(item => item.status === 'completed').length
  let demoRole: string | undefined
  if (demo) {
    try { demoRole = JSON.parse(localStorage.getItem('csm.demo.profile') || '{}').target_role } catch { /* Default to the example profile. */ }
  }
  return {
    plan, nodes, stats, records, week, thisWeek, complete,
    due: records.filter(record => record.next_review_at && new Date(record.next_review_at).getTime() <= Date.now()),
    role: demo ? demoRole || 'Agent 应用工程师' : profile?.profile.target_role || '',
    error: !demo && (profileQuery.error || planQuery.error || tree.error || ledger.error),
    loading: enabled && [profileQuery, planQuery, tree, ledger].some(query => query.isPending),
    retry: () => Promise.all([profileQuery.refetch(), planQuery.refetch(), tree.refetch(), ledger.refetch()]),
  }
}
