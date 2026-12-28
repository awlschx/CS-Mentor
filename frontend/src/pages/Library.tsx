import { useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { BookOpen, CheckCircle2, Database, FilePlus2, FileText, FolderOpen, Layers3, List, Plus, Search, Sprout, Upload, Workflow } from 'lucide-react'
import { api, saveTrace, subjects, useSession } from '../lib'
import { Evidence, RichText } from './KnowledgeParts'
import { flatTopics, ingestLocal, localDocuments, problem, retrieveLocal, useTopicTree, type DocumentInfo, type IngestResult, type Retrieval } from './knowledge-data'
import './tutor-library.css'

type View = 'documents' | 'import' | 'retrieve'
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
  const [filter, setFilter] = useState('')
  const [search, setSearch] = useState('')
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
  function changeView(next: View) { setView(next); setError(''); setNotice('') }
  const all = docs.data ?? []
  const filtered = all.filter(d => (!filter || d.subject === filter) && d.title.toLowerCase().includes(search.toLowerCase().trim()))
  async function refresh() {
    await Promise.all([['documents'], ['tree'], ['profile'], ['health']].map(queryKey => client.invalidateQueries({ queryKey })))
  }
  async function seed() {
    if (pending) return
    setPending('seed'); setError(''); setNotice('')
    try {
      if (demo) {
        setNotice('浏览器示例库已包含全部种子文档。')
      } else {
        const data = await api<{ nodes_created: number; documents_ingested: number; total_chunks: number; embedding_mode: string }>('/knowledge/seed', { method: 'POST' })
        setNotice('新增 ' + data.nodes_created + ' 个节点、' + data.documents_ingested + ' 篇文档，种子文档共 ' + data.total_chunks + ' 个切片。')
        saveTrace('种子知识库导入', data)
      }
      await refresh()
    } catch (e) { setError(problem(e)) } finally { setPending(null) }
  }
  async function ingest(e: FormEvent) {
    e.preventDefault()
    if (pending || title.trim().length < 2 || content.trim().length < 20) return
    setPending('import'); setError(''); setNotice('')
    try {
      const response = demo ? ingestLocal(title.trim(), subject, code, content.trim()) : await api<IngestResult>('/knowledge/documents', {
        method: 'POST', body: JSON.stringify({ title: title.trim(), subject, content: content.trim(), knowledge_node_code: code || null, source_type: 'markdown' }),
      })
      await refresh()
      setSearch(''); setFilter(''); setView('documents'); setTitle(''); setCode(''); setContent('')
      setNotice('《' + response.document.title + '》' + (response.deduplicated ? '内容相同，已复用原索引。' : '已入库。') + '共 ' + response.document.chunk_count + ' 个切片 · ' + response.embedding_mode)
      saveTrace('知识文档入库', { document: response.document.title, chunks: response.document.chunk_count, deduplicated: response.deduplicated, mode: response.embedding_mode })
    } catch (e) { setError(problem(e)) } finally { setPending(null) }
  }
  async function searchChunks(e: FormEvent) {
    e.preventDefault()
    if (pending || query.trim().length < 2) return
    setPending('retrieve'); setError(''); setResult(null)
    try {
      const data = demo ? retrieveLocal(query.trim(), scope) : await api<Retrieval>('/knowledge/retrieve', {
        method: 'POST', body: JSON.stringify({ query: query.trim(), subject: scope || null, top_k: 4 }),
      })
      setResult(data); saveTrace('知识库检索', data.debug)
    } catch (e) { setError(problem(e)) } finally { setPending(null) }
  }
  async function loadFile(file?: File) {
    if (!file) return
    try {
      const body = await file.text()
      setContent(body); if (!title) setTitle(file.name.replace(/\.[^.]+$/, '').slice(0, 255))
      setError('')
    } catch (e) { setError(problem(e)) }
    if (fileInput.current) fileInput.current.value = ''
  }
  const subjectOptions = Object.entries(subjects).map(([key, value]) => <option key={key} value={key}>{value}</option>)
  const embedding = demo ? '本地示例索引' : health.data?.embedding_mode?.startsWith('cloud') ? '云端向量索引' : health.data?.embedding_mode?.startsWith('local_hash') ? '本地哈希索引' : '索引状态待获取'
  return <div className="kb-page">
    <header className="page-heading"><div><h1>知识库管理</h1><p>管理 Tutor 使用的技术文档，检索并核对知识切片。</p></div><button className="btn primary" disabled={!!pending} onClick={() => changeView('import')}><Plus size={17}/>导入文档</button></header>
    <div className="kb-metrics">
      <div className="panel"><span className="kb-metric-icon"><FileText/></span><div><small>已索引文档</small><strong>{docs.data ? all.length : '—'} <i>篇</i></strong></div></div>
      <div className="panel"><span className="kb-metric-icon teal"><Layers3/></span><div><small>知识切片</small><strong>{docs.data ? all.reduce((s, d) => s + d.chunk_count, 0) : '—'} <i>个</i></strong></div></div>
      <div className="panel"><span className="kb-metric-icon amber"><Workflow/></span><div><small>索引模式</small><strong className="kb-mode-name">{embedding}</strong></div></div>
    </div>
    <section className="panel kb-library">
      <div className="kb-tabs">{([['documents', '文档列表', List], ['import', '导入 Markdown', FilePlus2], ['retrieve', '检索验证', Search]] as const).map(([k, l, Icon]) => <button disabled={!!pending} aria-pressed={k === view} key={k} onClick={() => changeView(k)}><Icon size={16}/>{l}</button>)}</div>
      {notice && <p className="kb-success" role="status"><CheckCircle2 size={16}/>{notice}</p>}
      {error && <div className="kb-warning" role="alert">{error}</div>}
      {view === 'documents' && <>
        <div className="kb-toolbar"><label className="kb-search"><Search size={16}/><input placeholder="搜索文档标题" aria-label="搜索文档标题" value={search} onChange={e => setSearch(e.target.value)} /></label><select aria-label="筛选文档学科" value={filter} onChange={e => setFilter(e.target.value)}><option value="">全部学科</option>{subjectOptions}</select><button className="btn" onClick={seed} disabled={!!pending}><Sprout size={16}/>{pending === 'seed' ? '正在导入…' : '导入种子库'}</button></div>
        {docs.isError ? <div role="alert" className="kb-empty">{problem(docs.error)}<button className="btn" onClick={() => docs.refetch()}>重新加载</button></div> : docs.isLoading ? <p className="kb-empty">正在读取文档索引…</p> : filtered.length ? <div className="kb-table-scroll"><table className="kb-table"><thead><tr><th>文档名称</th><th>学科</th><th>切片</th><th>状态</th></tr></thead><tbody>{filtered.map(d => <tr key={d.id}><td><div className="kb-doc-title"><span><FileText size={19}/></span><div><strong>{d.title}</strong><small>{d.source_type === 'curated_markdown' ? '种子文档' : 'Markdown 文档'}{d.created_at ? ' · ' + new Date(d.created_at).toLocaleDateString('zh-CN') : ''}</small></div></div></td><td>{subjects[d.subject] ?? d.subject}</td><td>{d.chunk_count}</td><td><span className="kb-status"><i/>{d.status === 'indexed' ? '已索引' : d.status}</span></td></tr>)}</tbody></table></div> : <div className="kb-empty"><FolderOpen size={30}/><strong>{all.length ? '没有找到匹配的文档' : '知识库中还没有文档'}</strong>{all.length ? <button className="btn" onClick={() => { setFilter(''); setSearch('') }}>清除筛选</button> : <button className="btn primary" onClick={seed} disabled={!!pending}>一键导入 CS 种子知识库</button>}</div>}
      </>}
      {view === 'import' && <form className="kb-import" onSubmit={ingest}>
        <div className="kb-import-head"><h2>导入 Markdown 文档</h2><input className="kb-hidden" ref={fileInput} type="file" accept=".md,.markdown,.txt,text/markdown,text/plain" aria-label="选择 Markdown 文件" onChange={e => void loadFile(e.target.files?.[0])}/><button type="button" className="btn" onClick={() => fileInput.current?.click()}><Upload size={15}/>读取本地文件</button></div>
        <div className="kb-fields"><label>文档标题<input required minLength={2} maxLength={255} value={title} onChange={e => setTitle(e.target.value)} placeholder="例如：InnoDB 事务隔离与锁机制"/></label><label>所属学科<select value={subject} onChange={e => { setSubject(e.target.value); setCode('') }}>{subjectOptions}</select></label><label>关联知识点<select value={code} onChange={e => setCode(e.target.value)}><option value="">仅关联学科</option>{topics.filter(t => t.subject === subject).map(t => <option value={t.code} key={t.code}>{t.name}</option>)}</select></label></div>
        <div className="kb-editor"><label><span>Markdown 正文</span><textarea aria-label="Markdown 正文" value={content} onChange={e => setContent(e.target.value)} required minLength={20} placeholder={'# 章节标题\n\n粘贴至少 20 个字符的技术笔记…'}/></label><div><span><BookOpen size={14}/>实时预览</span>{content.trim() ? <RichText text={content}/> : <p className="kb-preview-empty">预览将显示在这里</p>}</div></div>
        <div className="kb-import-foot"><small>{content.trim().length} 字符</small><button disabled={!!pending || title.trim().length < 2 || content.trim().length < 20} className="btn primary"><Database size={15}/>{pending === 'import' ? '正在切片并索引…' : '切片并入库'}</button></div>
      </form>}
      {view === 'retrieve' && <div className="kb-retrieve"><h2>验证知识检索</h2><form onSubmit={searchChunks} className="kb-toolbar"><label className="kb-search"><Search size={16}/><input required minLength={2} maxLength={1000} aria-label="检索问题" placeholder="输入技术问题或关键词" value={query} onChange={e => setQuery(e.target.value)}/></label><select aria-label="检索学科" value={scope} onChange={e => setScope(e.target.value)}><option value="">全部学科</option>{subjectOptions}</select><button disabled={!!pending || query.trim().length < 2} className="btn primary">{pending === 'retrieve' ? '检索中…' : '检索切片'}</button></form>
        {result ? <><div className="kb-debug-info"><span>命中 {result.items.length} 个切片</span><span>{result.debug.latency_ms} ms</span><span>{result.debug.rerank_mode}</span></div><Evidence result={result} prefix="library-result" expanded/></> : <div className="kb-empty"><Search size={25}/><p>输入问题后，可在这里核对命中文档与相关性得分。</p></div>}
      </div>}
    </section>
  </div>
}
