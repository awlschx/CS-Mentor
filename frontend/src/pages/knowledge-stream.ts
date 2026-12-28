import { apiResponse } from '../lib'
import { retrieveLocal, type Retrieval, type Topic } from './knowledge-data'

interface Observer {
  onRetrieval: (result: Retrieval) => void
  onText: (text: string) => void
}

// The event boundary, a UTF-8 character, and CRLF can all span network chunks.
export async function readTutorStream(response: Response, observer: Observer) {
  if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) {
    throw new Error('服务未返回答疑事件流，请检查 API 连接。')
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let doneEvent = false
  function process(frame: string) {
    const lines = frame.split(/\r?\n/)
    const event = lines.find(line => line.startsWith('event:'))?.slice(6).trim()
    const data = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
    if (!event || !data) return
    const message = JSON.parse(data)
    if (event === 'retrieval') observer.onRetrieval(message)
    if (event === 'token' && typeof message.content === 'string') observer.onText(message.content)
    if (event === 'done') doneEvent = true
    if (event === 'error') throw new Error(message.detail ?? message.message ?? '答疑服务返回异常。')
  }
  try {
    while (!doneEvent) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      let boundary: RegExpExecArray | null
      while ((boundary = /\r?\n\r?\n/.exec(buffer)) !== null) {
        process(buffer.slice(0, boundary.index))
        buffer = buffer.slice(boundary.index + boundary[0].length)
      }
      if (done) {
        if (buffer.trim()) process(buffer)
        break
      }
    }
    if (!doneEvent) throw new Error('连接中断，当前回答尚未完成。')
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}
export async function askTutor(question: string, topic: Topic | undefined, demo: boolean, signal: AbortSignal, observer: Observer) {
  if (!demo) {
    const response = await apiResponse('/learning/ask', {
      method: 'POST', signal, headers: { Accept: 'text/event-stream' },
      body: JSON.stringify({ question, subject: topic?.subject, knowledge_node_code: topic?.code }),
    })
    return readTutorStream(response, observer)
  }
  const result = retrieveLocal(question, topic?.subject, topic?.parent_id ? topic.code : undefined)
  observer.onRetrieval(result)
  const best = result.items[0]
  const explanation = best && result.debug.evidence_sufficient
    ? '从相关的示例笔记中，可以找到这段解释 [证据 1]：\n\n' + best.content
    : '本地示例库未找到直接证据。' + (topic?.description ? '\n\n**知识点概览**\n\n' + topic.description : '') + '\n\n你可以在知识库中导入相关笔记，再回到这里提问。'
  for (let i = 0; i < explanation.length; i += 16) {
    signal.throwIfAborted()
    observer.onText(explanation.slice(i, i + 16))
    await new Promise(resolve => setTimeout(resolve, 16))
  }
  signal.throwIfAborted()
}
