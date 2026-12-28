import { useMemo, useSyncExternalStore } from 'react'
import seed from '../../../data/seed/cs_knowledge_tree.json'
import { initialMastery, useDemoProgress } from '../lib'

export interface StudyNode {
  id: string
  code: string
  subject: string
  name: string
  difficulty: number
  description: string | null
  key_concepts: string[]
  children?: StudyNode[]
}

export interface PlanItemRead {
  id: string
  knowledge_node_id: string
  order_index: number
  week_number: number
  estimated_hours: number
  target_mastery: number
  reason: string | null
  learning_objectives: string[]
  status: string
  completed_at: string | null
}

export interface PlanRead {
  id: string
  title: string
  goal_summary: string | null
  target_weeks: number
  weekly_hours: number
  status: string
  version: number
  feedback_history: { version: number; feedback: string | null }[]
  confirmed_at: string | null
  created_at: string
  updated_at: string
  items: PlanItemRead[]
}

export const demoNodes: StudyNode[] = seed.nodes.map(node => ({ ...node, id: node.code }))

export function flattenTree(nodes: StudyNode[]): StudyNode[] {
  return nodes.flatMap(node => [node, ...flattenTree(node.children ?? [])])
}

const activePlanKey = 'csm.demo.activePlan'
const planEvent = 'csm-demo-plan-changed'
const planOrder = [
  'llm_agent.rag.hybrid_search', 'database.tx.mvcc_locks', 'network.tcp.handshake_wave',
  'dsa.hash_table', 'database.index.btree', 'llm_agent.orchestration.langgraph',
  'os.memory.virtual_memory', 'llm_agent.memory.knowledge_tracing', 'os.io.epoll_multiplexing',
  'network.tcp.congestion_control', 'database.log.wal_crash_recovery', 'dsa.tree_graph',
]

export function createDemoPlan(goal: string, weeks: number, hours: number, initial = false): PlanRead {
  const now = new Date().toISOString()
  const id = initial ? 'demo-plan' : `demo-plan-${Date.now()}`
  const codes = initial ? planOrder : planOrder.slice(0, Math.max(2, Math.min(weeks * 2, planOrder.length)))
  const weekNumbers = codes.map((_, index) => initial
    ? [1, 1, 1, 1, 1, 2, 2, 3, 3, 3, 4, 4][index]
    : 1 + Math.floor(index * weeks / codes.length))
  const items = codes.map((code, index): PlanItemRead => {
    const node = demoNodes.find(entry => entry.code === code)!
    const week = weekNumbers[index]
    const finished = initial && (index === 3 || index === 4)
    return {
      id: `${id}-${index + 1}`, knowledge_node_id: code, order_index: index + 1,
      week_number: week, estimated_hours: Number((hours / weekNumbers.filter(value => value === week).length).toFixed(1)),
      target_mastery: 0.8, completed_at: finished ? now : null,
      status: finished ? 'completed' : initial && index === 0 ? 'in_progress' : 'pending',
      reason: node.description, learning_objectives: node.key_concepts.slice(0, 3).map(concept => `结合实例解释 ${concept} 的作用`),
    }
  })
  return {
    id, title: initial ? 'Agent 应用工程师冲刺计划' : `${weeks} 周个性化学习计划`,
    goal_summary: goal, target_weeks: weeks, weekly_hours: hours, status: initial ? 'active' : 'draft',
    version: 1, feedback_history: [], confirmed_at: initial ? now : null, created_at: now, updated_at: now, items,
  }
}

const defaultPlan = createDemoPlan('掌握 Agent 检索与编排，巩固计算机基础面试考点。', 4, 10, true)

function subscribePlan(listener: () => void) {
  window.addEventListener('storage', listener)
  window.addEventListener(planEvent, listener)
  return () => {
    window.removeEventListener('storage', listener)
    window.removeEventListener(planEvent, listener)
  }
}

export function activateDemoPlan(plan: PlanRead) {
  localStorage.setItem(activePlanKey, JSON.stringify(plan))
  window.dispatchEvent(new Event(planEvent))
}

export function useDashboardDemoPlan(): PlanRead {
  const saved = useSyncExternalStore(subscribePlan, () => localStorage.getItem(activePlanKey))
  const { completed, mastery } = useDemoProgress()
  return useMemo(() => {
    let plan = defaultPlan
    if (saved) {
      try { plan = JSON.parse(saved) as PlanRead } catch { /* Restore the example plan if storage was cleared or corrupted. */ }
    }
    return {
      ...plan, items: plan.items.map(item => {
        if (completed.includes(item.knowledge_node_id) || (mastery[item.knowledge_node_id] ?? 0) >= item.target_mastery) {
          return { ...item, status: 'completed' }
        }
        if (item.status === 'pending' && mastery[item.knowledge_node_id] !== initialMastery[item.knowledge_node_id]) {
          return { ...item, status: 'in_progress' }
        }
        return item
      }),
    }
  }, [saved, completed, mastery])
}

export function lessonLink(path: string, node: StudyNode, item: PlanItemRead, plan: PlanRead) {
  const params = new URLSearchParams({ node_code: node.code, plan_id: plan.id, plan_item_id: item.id })
  return `${path}?${params}`
}
