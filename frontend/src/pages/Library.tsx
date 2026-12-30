import { useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  ArrowLeft, ArrowUpRight, BookOpen, CheckCircle2, Database, FileText, FolderOpen, Layers,
  MessagesSquare, Plus, Search, Sprout, Upload, X,
} from 'lucide-react'
import { api, saveTrace, subjects, useSession } from '../lib'
import { Evidence, RichText } from './KnowledgeParts'
import {
  flatTopics, ingestLocal, localDocuments, problem, retrieveLocal, useTopicTree,
  type DocumentInfo, type IngestResult, type Retrieval, type Topic,
} from './knowledge-data'
import './tutor-library.css'

type View = 'documents' | 'import' | 'retrieve'
const subjectOptions = Object.entries(subjects).map(([key, value]) => <option key={key} value={key}>{value}</option>)

function DocumentList({ docs, topics }: { docs: DocumentInfo[]; topics: Topic[] }) {
  const [filter, setFilter] = useState('')
  const [search, setSearch] = useState('')
  const filtered = docs.filter(d => (!filter || d.subject === filter) && d.title.toLowerCase().includes(search.toLowerCase().trim()))
  return <>
    <div className="kb-toolbar">
      <label className="kb-search">
        <Search size={16} />
        <input type="search" placeholder="搜索文档标题" aria-label="搜索文档标题" value={search} onChange={e => setSearch(e.target.value)} />
      </label>
      <select aria-label="筛选文档学科" value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="">全部学科</option>{subjectOptions}
      </select>
    </div>
    {filtered.length ? <table className="kb-docs">
      <thead><tr><th>文档名称</th><th>学科</th><th>切片数</th><th>索引状态</th><th>答疑</th></tr></thead>
      <tbody>{filtered.map(doc => {
        const topic = topics.find(t => t.id === doc.knowledge_node_id)
        const params = new URLSearchParams({ question: '请讲解《' + doc.title + '》中的核心概念。' })
        if (topic) params.set('node_code', topic.code)
        return <tr key={doc.id}>
          <td>
            <div className="kb-doc-title">
              <span><FileText size={20} /></span>
              <div>
                <strong>{doc.title}</strong>
                <small>
                  {doc.source_type === 'curated_markdown' ? '种子文档' : 'Markdown 文档'}
                  {doc.created_at && ' · ' + new Date(doc.created_at).toLocaleDateString('zh-CN')}
                </small>
              </div>
            </div>
          </td>
          <td>{subjects[doc.subject] ?? doc.subject}</td>
          <td>{doc.chunk_count}</td>
          <td>{doc.status === 'indexed' ? <span className="kb-indexed"><i />已索引</span> : doc.status}</td>
          <td><Link to={'/tutor?' + params} title="向导师提问" aria-label={'向导师提问 · ' + doc.title}><MessagesSquare size={16} /><span>提问</span></Link></td>
        </tr>
      })}</tbody>
    </table> : <div className="kb-empty">
      <FolderOpen size={29} />没有找到匹配的文档
      <button className="btn" onClick={() => { setFilter(''); setSearch('') }}>清除筛选</button>
    </div>}
  </>
}

export default function Library() {
  const { demo } = useSession()
  const client = useQueryClient()
  const tree = useTopicTree(demo)
  const topics = flatTopics(tree.data?.tree ?? [])
  const docs = useQuery({
    queryKey: ['documents', demo ? 'demo' : 'live'],
    queryFn: () => demo ? Promise.resolve(localDocuments()) : api<DocumentInfo[]>('/knowledge/documents'),
  })
  const health = useQuery({
    queryKey: ['health'], enabled: !demo,
    queryFn: () => api<{ embedding_mode: string }>('/system/health'), staleTime: 60_000,
  })
  const [view, setView] = useState<View>('documents')
  const [title, setTitle] = useState('')
  const [subject, setSubject] = useState('llm_agent')
  const [code, setCode] = useState('')
  const [content, setContent] = useState('')
  const [query, setQuery] = useState('')
  const [scope, setScope] = useState('')
  const [result, setResult] = useState<Retrieval | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState<'seed' | 'import' | 'retrieve' | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const busy = pending !== null
  const canImport = title.trim().length >= 2 && content.trim().length >= 20
  const all = docs.data ?? []
  const embedding = demo ? '本地示例索引' : health.data?.embedding_mode?.startsWith('cloud') ? '云端向量索引'
    : health.data?.embedding_mode?.startsWith('local_hash') ? '本地哈希索引' : health.data?.embedding_mode
  function changeView(next: View) {
    setView(next)
    setError('')
    setNotice('')
  }
  async function refresh() {
    setResult(null)
    await Promise.all([['documents'], ['tree'], ['profile'], ['health']].map(queryKey => client.invalidateQueries({ queryKey })))
  }
  async function seed() {
    if (busy) return
    setPending('seed')
    changeView('documents')
    try {
      if (demo) {
        setNotice('本地演示已包含全部种子文档。')
      } else {
        const data = await api<{ nodes_created: number; documents_ingested: number; total_chunks: number }>('/knowledge/seed', { method: 'POST' })
        setNotice('新增 ' + data.nodes_created + ' 个知识点、' + data.documents_ingested + ' 篇文档，种子文档共 ' + data.total_chunks + ' 个切片。')
        saveTrace('种子知识库导入', data)
      }
      await refresh()
    } catch (e) { setError(problem(e)) } finally { setPending(null) }
  }
  async function ingest(e: FormEvent) {
    e.preventDefault()
    if (busy || !canImport) return
    setPending('import')
    setError('')
    try {
      const response = demo ? ingestLocal(title.trim(), subject, code, content.trim()) : await api<IngestResult>('/knowledge/documents', {
        method: 'POST',
        body: JSON.stringify({ title: title.trim(), subject, content: content.trim(), knowledge_node_code: code || null, source_type: 'markdown' }),
      })
      await refresh()
      setView('documents')
      setTitle('')
      setCode('')
      setContent('')
      setNotice('《' + response.document.title + '》' + (response.deduplicated ? '内容相同，已复用原索引。' : '已入库。') + '共 ' + response.document.chunk_count + ' 个切片。')
      saveTrace('知识文档入库', { document: response.document.title, chunks: response.document.chunk_count, deduplicated: response.deduplicated, mode: response.embedding_mode })
    } catch (cause) { setError(problem(cause)) } finally { setPending(null) }
  }
  async function searchChunks(e: FormEvent) {
    e.preventDefault()
    if (busy || query.trim().length < 2) return
    setPending('retrieve')
    setError('')
    setResult(null)
    try {
      const data = demo ? retrieveLocal(query.trim(), scope) : await api<Retrieval>('/knowledge/retrieve', {
        method: 'POST', body: JSON.stringify({ query: query.trim(), subject: scope || null, top_k: 4 }),
      })
      setResult(data)
      saveTrace('知识库检索', data.debug)
    } catch (cause) { setError(problem(cause)) } finally { setPending(null) }
  }
  async function loadFile(file?: File) {
    if (!file) return
    try {
      const body = await file.text()
      setContent(body)
      if (!title) setTitle(file.name.replace(/\.[^.]+$/, '').slice(0, 255))
      setError('')
    } catch (e) { setError(problem(e)) }
    if (fileInput.current) fileInput.current.value = ''
  }

  return <div className="kb-library">
    <header className="page-heading">
      {view === 'import' ? <>
        <div>
          <h1>导入文档</h1>
          <p>{demo ? '演示模式下，导入的笔记只保存在当前浏览器。' : '导入 Markdown 笔记后，就能在答疑时引用原文。'}</p>
        </div>
        <button className="btn" disabled={busy} onClick={() => changeView('documents')}><ArrowLeft size={16} />返回知识库</button>
      </> : <>
        <div>
          <h1>知识库</h1>
          <p>
            {docs.data ? all.length + ' 篇文档 · ' + all.reduce((sum, d) => sum + d.chunk_count, 0) + ' 个切片' : '管理答疑时引用的资料'}
            {embedding && ' · ' + embedding}
          </p>
        </div>
        <div className="kb-actions">
          <button className="btn" disabled={busy} onClick={seed}><Sprout size={16} />{pending === 'seed' ? '正在导入…' : '导入种子库'}</button>
          <button className="btn primary" disabled={busy} onClick={() => changeView('import')}><Plus size={17} />导入文档</button>
        </div>
      </>}
    </header>
    {notice && <div className="kb-success" role="status"><CheckCircle2 size={17} /><span>{notice}</span>
      <button type="button" className="icon-btn" aria-label="关闭提示" onClick={() => setNotice('')}><X size={15} /></button>
    </div>}
    {error && <div className="kb-warning" role="alert">{error}</div>}
    {view === 'import' ? <form className="kb-import panel" onSubmit={ingest}>
      <fieldset disabled={busy}>
        <div className="kb-fields">
          <label className="field">文档标题
            <input required minLength={2} maxLength={255} value={title} onChange={e => setTitle(e.target.value)} placeholder="例如，InnoDB 事务隔离与锁机制" />
          </label>
          <label className="field">所属学科
            <select value={subject} onChange={e => { setSubject(e.target.value); setCode('') }}>{subjectOptions}</select>
          </label>
          <label className="field">关联知识点
            <select disabled={tree.isLoading || tree.isError} value={code} onChange={e => setCode(e.target.value)}>
              <option value="">{tree.isLoading ? '正在加载…' : '仅关联学科'}</option>
              {topics.filter(t => t.subject === subject).map(t => <option value={t.code} key={t.code}>{t.name}</option>)}
            </select>
          </label>
        </div>
        {tree.isError && <div className="kb-warning">知识点加载失败，当前仅关联学科。<button type="button" onClick={() => tree.refetch()}>重试</button></div>}
        <div className="kb-editor">
          <div>
            <header>
              <label htmlFor="kb-markdown">Markdown 正文</label>
              <input hidden ref={fileInput} type="file" accept=".md,.markdown,.txt,text/markdown,text/plain"
                aria-label="选择 Markdown 文件" onChange={e => void loadFile(e.target.files?.[0])} />
              <button type="button" onClick={() => fileInput.current?.click()}><Upload size={14} />读取本地文件</button>
            </header>
            <textarea id="kb-markdown" value={content} onChange={e => setContent(e.target.value)} required minLength={20}
              placeholder={'# 章节标题\n\n在这里粘贴笔记，正文至少 20 个字符。'} />
          </div>
          <div>
            <header><BookOpen size={15} />实时预览</header>
            {content.trim() ? <RichText text={content} /> : <div className="kb-empty"><FileText size={24} />输入内容后查看排版</div>}
          </div>
        </div>
        <footer>
          <small>{content.trim().length} 字符{content.trim().length < 20 && ' / 至少 20 字符'}</small>
          <button disabled={!canImport || busy} className="btn primary"><Database size={16} />{pending === 'import' ? '正在建立索引…' : '切片并入库'}</button>
        </footer>
      </fieldset>
    </form> : <section className="panel kb-catalogue">
      <div className="kb-tabs">
        <button disabled={busy} aria-pressed={view === 'documents'} onClick={() => changeView('documents')}><FileText size={16} />文档列表</button>
        <button disabled={busy} aria-pressed={view === 'retrieve'} onClick={() => changeView('retrieve')}><Layers size={16} />检索验证</button>
      </div>
      {view === 'documents' ? docs.isError ? <div role="alert" className="kb-empty">
        {problem(docs.error)}<button className="btn" onClick={() => docs.refetch()}>重新加载</button>
      </div> : docs.isLoading ? <p className="kb-empty">正在读取文档…</p>
        : all.length ? <DocumentList docs={all} topics={topics} />
          : <div className="kb-empty"><FolderOpen size={30} />还没有文档
            <button className="btn primary" onClick={seed} disabled={busy}>导入 CS 种子知识库</button>
          </div>
        : <section className="kb-retrieve">
          <form onSubmit={searchChunks} className="kb-toolbar">
            <label className="kb-search">
              <Search size={16} />
              <input required minLength={2} maxLength={1000} aria-label="检索问题" placeholder="输入问题或关键词" ref={searchInput}
                value={query} disabled={busy} onChange={e => { setQuery(e.target.value); setResult(null) }} />
            </label>
            <select aria-label="检索学科" value={scope} disabled={busy} onChange={e => { setScope(e.target.value); setResult(null) }}>
              <option value="">全部学科</option>{subjectOptions}
            </select>
            <button disabled={busy || query.trim().length < 2} className="btn primary">{pending === 'retrieve' ? '检索中…' : '检索切片'}</button>
          </form>
          {result ? <>
            <div className="kb-results">
              <span>找到 {result.items.length} 个切片 · {result.debug.latency_ms} ms · {result.debug.rerank_mode}</span>
              <Link to={'/tutor?' + new URLSearchParams({ question: result.debug.original_query })}>去答疑 <ArrowUpRight size={15} /></Link>
            </div>
            <Evidence result={result} prefix="library-result" expanded />
          </> : <div className="kb-empty" role="status">
            <Search size={26} />
            {busy ? '正在匹配资料…' : <>
              <span>检索资料，核对命中的原文与相关度。</span>
              <div className="kb-concepts">
                {['RAG 混合检索', 'MVCC', 'TCP 三次握手'].map(word => <button key={word}
                  onClick={() => { setQuery(word); searchInput.current?.focus() }}>{word}</button>)}
              </div>
            </>}
          </div>}
        </section>}
    </section>}
  </div>
}
