import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeHighlight from 'rehype-highlight'
import rehypeKatex from 'rehype-katex'

// Native MathML stays selectable and avoids a separate set of fonts.
export default function Content({ children, cite }: { children: string; cite?: (index: number) => void }) {
  return <Markdown remarkPlugins={[remarkGfm, remarkMath]}
    rehypePlugins={[[rehypeKatex, { output: 'mathml' }], rehypeHighlight]}
    components={{
      a: ({ href, children }) => {
        const index = href?.match(/^#chunk-(\d+)$/)?.[1]
        return index && cite
          ? <button type="button" className="kb-citation" onClick={() => cite(Number(index))}>{children}</button>
          : <a href={href} target="_blank" rel="noreferrer">{children}</a>
      },
    }}>{children}</Markdown>
}
