import { BookOpen, ChevronDown, FileText, TriangleAlert } from 'lucide-react'
import Content from '../Content'
import type { Retrieval } from './knowledge-data'

export function RichText({ text, cite }: { text: string; cite?: (index: number) => void }) {
  const markdown = cite ? text.replace(/\[证据\s*(\d+)\](?!\()/g, '[来源 $1](#chunk-$1)') : text
  return <div className="kb-prose">
    <Content cite={cite}>{markdown}</Content>
  </div>
}

const sourceNames: Record<string, string> = {
  vector: '向量检索', fts: '全文检索', local: '本地关键词',
}

export function Evidence({ result, prefix, expanded = false }: { result: Retrieval; prefix: string; expanded?: boolean }) {
  return <div className="kb-evidence">
    {result.items.length > 0 && <details id={prefix + '-sources'} open={expanded}>
      <summary>
        <BookOpen size={15} />参考资料 · {result.items.length} 条
        <ChevronDown size={15} />
      </summary>
      {result.items.map((item, i) =>
        <details id={prefix + '-chunk-' + (i + 1)} key={item.chunk_id} className="kb-source">
          <summary>
            <FileText size={16} />
            <span><strong>{i + 1}. {item.document_title}</strong><small>{item.heading_path}</small></span>
            <ChevronDown size={14} />
          </summary>
          <div className="kb-source-labels">
            {item.recall_sources.map(source => <span key={source}>{sourceNames[source] ?? source}</span>)}
            相关度 {item.rerank_score.toFixed(3)}
          </div>
          <RichText text={item.content} />
        </details>
      )}
    </details>}
    {!result.debug.evidence_sufficient && <div className="kb-warning">
      <TriangleAlert size={16} />{result.items.length
        ? '这些资料与问题的相关性较低，请对照原文核实。'
        : '知识库中没有直接匹配的资料。可以换个关键词，或补充相关笔记。'}
    </div>}
  </div>
}

export function showCitation(prefix: string, index: number) {
  const group = document.getElementById(prefix + '-sources') as HTMLDetailsElement | null
  const card = document.getElementById(prefix + '-chunk-' + index) as HTMLDetailsElement | null
  if (group && card) {
    group.open = true
    card.open = true
    card.querySelector('summary')?.focus({ preventScroll: true })
    card.scrollIntoView({ block: 'nearest' })
  }
}
