import type { StudyNode } from './planData'

export const questionTypes = { single_choice: '单选题', short_answer: '简答题', scenario: '场景题', coding: '代码题' }
export type QuestionType = keyof typeof questionTypes
export interface Question {
  id: string
  knowledge_node_id: string
  plan_item_id: string | null
  question_type: QuestionType
  difficulty: number
  question_text: string
  options: { key: string; text: string }[] | null
  source_chunk_ids: string[]
  created_at: string
}

export interface Evaluation {
  attempt_id: string
  question_id: string
  knowledge_node_id: string
  score: number
  is_correct: boolean
  matched_points: string[]
  missing_points: string[]
  misconceptions: string[]
  feedback: string
  next_action: 'advance' | 'review_concept' | 'retry_easier' | null
  mastery_before: number
  mastery_after: number
  reference_answer: string
  scoring_rubric: string[]
  created_at: string
}

interface PracticeCase {
  choice: string
  alternatives: string[]
  scenario: string
  coding: string
  points: [string, string[]][]
}

const cases: Record<string, PracticeCase> = {
  'llm_agent.rag.hybrid_search': {
    choice: '并行召回语义相近与关键词匹配的片段，融合排名后重新排序。',
    alternatives: ['将所有文档传给生成模型，在生成答案后选择引用。', '分别取得两路原始得分，直接相加即可保证得分可比。', '仅按向量距离取前几条片段，再统计每条片段的字数。'],
    scenario: '知识库既有缩写也有长篇原理说明。只用向量检索时，精确术语经常漏召回。你会怎样设计检索和重排流程？',
    coding: '用伪代码实现双路召回与排名融合，说明怎样对重复片段去重并返回最相关的 3 条结果。',
    points: [['使用向量检索召回语义相近的片段', ['语义', '向量', 'vector']], ['使用全文检索保留精确术语匹配', ['关键词', '全文', 'fts', 'bm25']], ['根据两路排名融合并重排候选片段', ['融合', 'rrf', '重排', 'rerank']]],
  },
  'database.tx.mvcc_locks': {
    choice: '一致性读结合 ReadView 的可见性规则和 Undo 版本链查找可见记录。',
    alternatives: ['每次快照读都给整张表加排他锁。', 'ReadView 自身保存表中所有记录的历史副本。', '只要事务还未提交，其他事务便不能读取该行的任何历史值。'],
    scenario: '同一行数据正在被另一个事务修改。请解释 InnoDB 的一致性读如何获取可见记录，并比较读已提交与可重复读的快照时机。',
    coding: '写出查找可见行版本的伪代码，说明如何利用 ReadView 判断和 Undo 版本链遍历处理未提交的修改。',
    points: [['根据 ReadView 和事务 ID 判断版本可见性', ['readview', 'read view', '事务id', '可见性']], ['沿 Undo 版本链回溯历史行', ['undo', '版本链']], ['区分读已提交按语句建快照与可重复读复用快照', ['隔离级别', '读已提交', '可重复读', '快照']]],
  },
  'network.tcp.handshake_wave': {
    choice: '第三次握手确认对端初始序列号，双方随后按约定的序列空间传输。',
    alternatives: ['客户端发出 SYN 后，服务端已经确认两个方向都可用。', '三次握手用于交换本条连接的全部应用层数据。', '第三次握手会向服务端发送 FIN，关闭发送方向。'],
    scenario: '客户端发出 SYN，收到服务端的 SYN + ACK 后又发送 ACK。请从双方初始序列号和状态变化解释这三个报文的作用。',
    coding: '用伪代码描述客户端从发送 SYN 到连接建立的状态转换，并给出最后一个 ACK 的确认号。',
    points: [['客户端使用 SYN 通告自己的初始序列号', ['syn', '初始序列号']], ['服务端回应 SYN + ACK 并通告自己的序列号', ['syn+ack', 'syn + ack', '服务端序列号']], ['客户端确认服务端序列号加一，连接进入已建立状态', ['+1', '加一', 'established', '已建立']]],
  },
}

function practiceCase(node: StudyNode): PracticeCase {
  return cases[node.code] ?? {
    choice: node.description || `需要结合 ${node.key_concepts.join('、')} 理解该机制。`,
    alternatives: ['所有输入无论规模与分布如何，都具有完全相同的执行成本。', '增加并发即可消除该机制所涉及的全部资源约束。', '仅观察平均响应时间即可确定每个请求的执行路径。'],
    scenario: `在排查涉及「${node.name}」的性能问题时，你会关注哪些机制？请给出一个实例，说明判断依据。`,
    coding: `请用伪代码描述「${node.name}」的一段典型处理流程，并说明其中的数据结构与关键步骤。`,
    points: node.key_concepts.slice(0, 3).map(term => [`说明 ${term} 在这一机制中的作用`, [term, ...term.split(/\s+(?=[A-Z\u4e00-\u9fff])/).filter(word => word.length >= 3)]]),
  }
}

export function demoQuestion(node: StudyNode, type: QuestionType, difficulty: number, itemId: string | null): Question {
  const example = practiceCase(node)
  const questionText: Record<QuestionType, string> = {
    single_choice: `关于「${node.name}」，以下哪种描述最准确？`,
    short_answer: `请解释「${node.name}」的工作过程，并给出你判断其适用场景的依据。`,
    scenario: example.scenario, coding: example.coding,
  }
  const correctIndex = Math.floor(Math.random() * 4)
  const options = [...example.alternatives]
  options.splice(correctIndex, 0, example.choice)
  return {
    id: `demo-question-${Date.now()}`, knowledge_node_id: node.id, plan_item_id: itemId,
    question_type: type, difficulty, question_text: questionText[type],
    options: type === 'single_choice' ? options.map((text, index) => ({ key: 'ABCD'[index], text })) : null,
    source_chunk_ids: [], created_at: new Date().toISOString(),
  }
}

export function demoEvaluation(node: StudyNode, question: Question, answer: string, previous: number | undefined): Evaluation {
  const example = practiceCase(node)
  const choice = question.options?.find(option => option.text === example.choice)
  const normalized = answer.toLowerCase()
  const checks = choice ? [[example.choice, answer === choice.key] as const] : example.points.map(([point, terms]) =>
    [point, terms.some(term => normalized.includes(term.toLowerCase()))] as const)
  const matched = checks.filter(([, hit]) => hit).map(([text]) => text)
  const missing = checks.filter(([, hit]) => !hit).map(([text]) => text)
  const score = Math.round(100 * matched.length / Math.max(1, checks.length))
  const before = previous ?? 0
  const alpha = previous === undefined ? 0.55 : 0.35
  const target = Math.min(1, score / 100 * (0.85 + 0.05 * question.difficulty))
  return {
    question_id: question.id, knowledge_node_id: node.id, attempt_id: `demo-attempt-${Date.now()}`,
    score, is_correct: score >= 60, matched_points: matched, missing_points: missing,
    misconceptions: choice && choice.key !== answer ? [`所选选项与「${node.name}」的工作原理不符。`] : [],
    feedback: score === 100 ? '本次采分点已全部命中，可以继续挑战下一档难度。' : `已覆盖 ${matched.length} 项，建议先复盘「${missing[0]}」。`,
    next_action: score >= 80 ? 'advance' : score >= 40 ? 'review_concept' : 'retry_easier',
    mastery_before: before, mastery_after: Number(((1 - alpha) * before + alpha * target).toFixed(4)),
    scoring_rubric: checks.map(([text]) => text),
    reference_answer: choice ? `选项 ${choice.key}。\n\n${example.choice}` : `${example.choice}\n\n${example.points.map(([point]) => `- ${point}`).join('\n')}`,
    created_at: new Date().toISOString(),
  }
}
