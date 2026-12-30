import { useQuery } from '@tanstack/react-query'
import seed from '../../../data/seed/cs_knowledge_tree.json'
import { api } from '../lib'

export interface Topic {
  id: string
  code: string
  name: string
  subject: string
  parent_id: string | null
  description: string | null
  key_concepts: string[]
  prerequisites: string[]
  difficulty: number
  children: Topic[]
}
export interface TopicTree { tree: Topic[]; total_nodes: number; subjects: string[] }
export interface DocumentInfo {
  id: string
  title: string
  subject: string
  knowledge_node_id: string | null
  source_type: string
  chunk_count: number
  status: string
  created_at: string
}
export interface Chunk {
  chunk_id: string
  document_id: string
  document_title: string
  heading_path: string
  content: string
  recall_sources: string[]
  rerank_score: number
}
interface DebugInfo {
  original_query: string
  rewritten_query: string
  extracted_keywords: string[]
  rewrite_mode: string
  embedding_mode: string
  rerank_mode: string
  vector_candidates: number
  fts_candidates: number
  evidence_sufficient: boolean
  latency_ms: number
}
export interface Retrieval { items: Chunk[]; debug: DebugInfo }
export interface IngestResult { document: DocumentInfo; deduplicated: boolean; embedding_mode: string }

const seedTopics: Topic[] = seed.nodes.map(node => ({ ...node, id: node.code, parent_id: node.parent_code, children: [] }))
const byCode = new Map(seedTopics.map(node => [node.code, node]))
for (const node of seedTopics) {
  if (node.parent_id) byCode.get(node.parent_id)?.children.push(node)
}
const sampleTree: TopicTree = {
  tree: seedTopics.filter(node => !node.parent_id),
  total_nodes: seedTopics.length,
  subjects: [...new Set(seedTopics.map(node => node.subject))],
}
export function useTopicTree(demo: boolean) {
  return useQuery({
    queryKey: demo ? ['tree', 'demo'] : ['tree'],
    queryFn: () => demo ? Promise.resolve(sampleTree) : api<TopicTree>('/knowledge/tree'),
  })
}
export function flatTopics(roots: Topic[]): Topic[] {
  return roots.flatMap(root => [root, ...flatTopics(root.children)])
}
export function problem(error: unknown) {
  return error instanceof Error ? error.message : '请求失败，请稍后重试。'
}

// Demo documents come from the same Markdown files as the Python seed command.
type LocalDocument = DocumentInfo & { content: string }
const localKey = 'cs-mentor:demo:knowledge-docs:v1'
function sections(content: string, title: string) {
  const result: { path: string; text: string }[] = []
  let headings: { level: number; label: string }[] = []
  let lines: string[] = []
  let fence = false
  function flush() {
    const text = lines.join('\n').trim()
    if (text) result.push({ path: headings.map(h => h.label).join(' > ') || title, text })
    lines = []
  }
  for (const line of content.replace(/\r\n/g, '\n').split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) fence = !fence
    const heading = !fence && /^(#{1,6})\s+(.+)/.exec(line)
    if (heading) {
      flush()
      headings = headings.filter(h => h.level < heading[1].length)
      headings.push({ level: heading[1].length, label: heading[2] })
    } else lines.push(line)
  }
  flush()
  return result
}
const rawDocs = import.meta.glob('../../../data/docs/*.md', { eager: true, import: 'default', query: '?raw' }) as Record<string, string>
const seedDocs: LocalDocument[] = Object.entries(rawDocs).map(([file, source]) => {
  const normalized = source.replace(/\r\n/g, '\n')
  const [, front = ''] = /^---\n([\s\S]*?)\n---\n/.exec(normalized) ?? []
  const meta = Object.fromEntries(front.split('\n').map(line => {
    const delimiter = line.indexOf(':')
    return [line.slice(0, delimiter), line.slice(delimiter + 1).trim()]
  }))
  const content = normalized.replace(/^---\n[\s\S]*?\n---\n/, '').trim()
  return {
    id: file.split('/').pop()!, title: meta.title, subject: meta.subject,
    knowledge_node_id: meta.knowledge_node_code ?? null, content,
    chunk_count: sections(content, meta.title).length, created_at: '',
    source_type: 'curated_markdown', status: 'indexed',
  }
})
function addedDocs(): LocalDocument[] {
  try { return JSON.parse(localStorage.getItem(localKey) ?? '[]') }
  catch { return [] }
}
export function localDocuments() { return [...addedDocs(), ...seedDocs] }
export function ingestLocal(title: string, subject: string, code: string, content: string): IngestResult {
  const existing = localDocuments().find(d => d.title === title && d.subject === subject && d.content === content)
  if (existing) return { document: existing, deduplicated: true, embedding_mode: '本地示例索引' }
  const entry: LocalDocument = {
    id: crypto.randomUUID(), title, subject, knowledge_node_id: code || null, content,
    chunk_count: sections(content, title).length, created_at: new Date().toISOString(),
    source_type: 'markdown', status: 'indexed',
  }
  localStorage.setItem(localKey, JSON.stringify([entry, ...addedDocs()]))
  return { document: entry, deduplicated: false, embedding_mode: '本地示例索引' }
}
export function retrieveLocal(query: string, subject?: string, code?: string): Retrieval {
  const start = performance.now()
  const words = [...new Set(query.toLowerCase().match(/[a-z0-9_+.-]+|[\u3400-\u9fff]/g) ?? [])]
  // A technical term in a heading should outrank a passing mention in another course.
  const terms = words.filter(word => word.length > 1)
  const headingMatches = (path: string) => terms.filter(term => path.toLowerCase().includes(term)).length
  const items = localDocuments()
    .filter(d => (!subject || d.subject === subject) && (!code || code === d.knowledge_node_id))
    .flatMap(d => sections(d.content, d.title).map((section, i) => {
      const text = (section.path + section.text).toLowerCase()
      const score = words.filter(word => text.includes(word)).length / Math.max(1, words.length)
      return {
        chunk_id: d.id + '-' + i, document_id: d.id, document_title: d.title,
        heading_path: section.path, content: section.text, recall_sources: ['local'], rerank_score: score,
      }
    }))
    .filter(item => item.rerank_score > 0)
    .sort((a, b) => b.rerank_score - a.rerank_score || headingMatches(b.heading_path) - headingMatches(a.heading_path))
  return {
    items: items.slice(0, 4),
    debug: {
      original_query: query, rewritten_query: query, extracted_keywords: terms,
      rewrite_mode: 'disabled', embedding_mode: '本地示例索引', rerank_mode: '本地词项匹配',
      vector_candidates: 0, fts_candidates: 0, evidence_sufficient: (items[0]?.rerank_score ?? 0) >= 0.25,
      latency_ms: Math.round((performance.now() - start) * 100) / 100,
    },
  }
}
