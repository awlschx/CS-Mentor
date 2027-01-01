import { useQuery } from '@tanstack/react-query'
import { Activity, Database, Trash2, X } from 'lucide-react'
import { api, useSession, useTrace } from './lib'

interface SystemHealth {
  postgres_connected: boolean
  pgvector_enabled: boolean
  redis_connected: boolean
  llm_mode: string
  embedding_mode: string
  rerank_mode: string
  stats: { knowledge_nodes: number; kb_documents: number; kb_chunks: number }
}

function Metrics({ rows }: {rows: Record<string, unknown>}) {
  return <dl className="record-data">{Object.entries(rows).map(([name, value]) =>
    value != null && value !== '' && <div key={name}><dt>{name}</dt><dd>{String(value)}</dd></div>)}</dl>
}

function TraceSummary({ payload }: { payload: unknown }) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null
  const d = payload as Record<string, unknown>
  if ('vector_candidates' in d || 'rewritten_query' in d) {
    return <Metrics rows={{
      原始问题: d.original_query, 检索改写: d.rewritten_query !== d.original_query ? d.rewritten_query : null,
      关键词: Array.isArray(d.extracted_keywords) ? d.extracted_keywords.join(' · ') : null,
      候选片段: '向量 ' + (d.vector_candidates ?? 0) + ' · 全文 ' + (d.fts_candidates ?? 0),
      重排方式: d.rerank_mode, 检索用时: (d.latency_ms ?? 0) + ' ms',
      证据: d.evidence_sufficient ? '充分' : '置信度较低',
    }}/>
  }
  if ('mastery_after' in d) {
    const percent = (value: unknown) => Math.round(Number(value) * 100) + '%'
    return <Metrics rows={{得分: d.score, 掌握度: percent(d.mastery_before) + ' → ' + percent(d.mastery_after), 下一步: d.next_action}}/>
  }
  if ('question_id' in d) return <Metrics rows={{
    考点: d.node_code, 难度: 'L' + d.difficulty,
    引用片段: Array.isArray(d.source_chunk_ids) ? d.source_chunk_ids.length : null,
  }}/>
  if ('plan_id' in d) return <Metrics rows={{流程节点: d.node, 计划版本: 'V' + d.version, 任务数: d.tasks}}/>
  if ('interview_id' in d) return <Metrics rows={{
    会话状态: d.status === 'completed' ? '已完成结场' : '进行中（挂起等待作答）',
    考点进度: d.progress,
    最新节点: d.action,
  }}/>
  if ('asr_model' in d) return <Metrics rows={{
    语音模型: d.asr_model,
    转写字数: d.chars + ' 字',
    术语纠错: d.post_corrected ? '已按面试题上下文纠错' : null,
    识别耗时: d.latency_ms + ' ms',
  }}/>
  if ('match_score' in d && 'gaps' in d) return <Metrics rows={{
    目标岗位: d.target_role,
    综合匹配度: d.match_score + ' 分',
    待补缺口: d.gaps + ' 项',
  }}/>
  return null
}

export default function Inspector({ onClose }: { onClose: () => void }) {
  const { demo } = useSession()
  const { recent } = useTrace()
  const health = useQuery({
    queryKey: ['health'], enabled: !demo, queryFn: () => api<SystemHealth>('/system/health'), staleTime: 45_000,
  })
  const h = health.data
  return <aside className="logbook">
    <div className="sheet-caption">
      <Activity size={19}/><h2>Agent 运行记录</h2>
      {!!recent.length && <button className="icon-btn" title="清空记录" aria-label="清空记录" onClick={() => useTrace.setState({ recent: [] })}><Trash2 size={16}/></button>}
      <button className="icon-btn" aria-label="关闭运行记录" onClick={onClose}><X size={18}/></button>
    </div>
    <details className="log-health" open={!recent.length}>
      <summary><Database size={16}/>{demo ? '本地演示环境' : '服务状态'}</summary>
      {demo ? <Metrics rows={{知识检索: '本地文档匹配', 学习计划: '模拟生成和审核', 练习记录: '浏览器本地存储'}}/> :
        h ? <Metrics rows={{
          PostgreSQL: h.pgvector_enabled ? 'pgvector 已启用' : h.postgres_connected ? '已连接' : '未连接',
          Redis: h.redis_connected ? '已连接' : '未连接', 语言模型: h.llm_mode, 向量模型: h.embedding_mode, 重排: h.rerank_mode,
          知识库: h.stats.knowledge_nodes + ' 个考点 · ' + h.stats.kb_chunks + ' 个片段',
        }}/> : health.isError ? <button className="btn" onClick={() => health.refetch()}>重新检测</button> : '正在检测…'}
    </details>
    {!recent.length && <p className="log-empty">暂无记录。制定计划、提问或练习后，可以在这里查看最近 10 次运行的细节。</p>}
    {recent.map((entry, index) => <article key={entry.time + index}>
      <div><strong>{entry.title}</strong><time>{new Date(entry.time).toLocaleTimeString('zh-CN', { hour12: false })}</time></div>
      <TraceSummary payload={entry.data}/>
      <details><summary>原始数据</summary><pre>{JSON.stringify(entry.data, null, 2)}</pre></details>
    </article>)}
  </aside>
}