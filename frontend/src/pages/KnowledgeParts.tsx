import { useState } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import { BookOpen, ChevronDown, FileText, TriangleAlert } from 'lucide-react'
import { type Retrieval } from './knowledge-data'

export function RichText({ text, cite }: { text: string; cite?: (index: number) => void }) {
  const markdown = cite ? text.replace(/\[证据\s*(\d+)\](?!\()/g, '[$&](#chunk-$1)') : text
  return <div className="kb-prose"><Markdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]}
    components={{ a: ({ href, children }) => {
      const reference = href?.match(/^#chunk-(\d+)$/)
      return reference && cite
        ? <button className="kb-citation" onClick={() => cite(Number(reference[1]))}>{children}</button>
        : <a href={href} target="_blank" rel="noreferrer">{children}</a>
    } }}>{markdown}</Markdown></div>
}
export function Evidence({ result, prefix, expanded = false }: { result: Retrieval; prefix: string; expanded?: boolean }) {
  const [open, setOpen] = useState(expanded)
  return <div className="kb-evidence-group">
    <details id={prefix + '-sources'} open={open} onToggle={e => setOpen(e.currentTarget.open)}>
      <summary><BookOpen size={15} /><strong>参考证据</strong><span>{result.items.length} 个切片</span><ChevronDown size={14} /></summary>
      <div className="kb-evidence-list">{result.items.length ? result.items.map((item, i) =>
        <details id={prefix + '-chunk-' + (i + 1)} key={item.chunk_id} className="kb-evidence">
          <summary><FileText size={15} /><div><strong>{i + 1}. {item.document_title}</strong><small>{item.heading_path}</small></div><ChevronDown size={14} /></summary>
          <div className="kb-source-meta">{item.recall_sources.map(source => <span className={'kb-channel ' + source} key={source}>{({ vector: 'Vector 语义', fts: 'FTS 关键词', local: '本地词项' })[source] ?? source}</span>)}<span>相关度 {item.rerank_score.toFixed(3)}</span></div>
          <RichText text={item.content} />
        </details>) : <p className="muted">未找到匹配切片。</p>}</div>
    </details>
    {!result.debug.evidence_sufficient && <div className="kb-warning"><TriangleAlert size={16} />本地知识库缺少高置信度证据，请对照原始资料核实。</div>}
  </div>
}
export function showCitation(prefix: string, index: number) {
  const group = document.getElementById(prefix + '-sources') as HTMLDetailsElement | null
  const card = document.getElementById(prefix + '-chunk-' + index) as HTMLDetailsElement | null
  if (group && card) {
    group.open = true
    card.open = true
    card.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    card.querySelector('summary')?.focus({ preventScroll: true })
  }
}
