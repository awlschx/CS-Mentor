type Criterion = { label: string; terms: string[] }
type Prompt = { question: string; criteria: Criterion[] }
type Topic = { title: string; node: string; opening: Prompt; stretch: Prompt; clarify: Prompt }

function criterion(label: string, ...terms: string[]): Criterion { return { label, terms } }

const topics: Record<string, Topic> = {
  retrieval: {
    title: '混合检索与重排', node: 'llm_agent.rag.hybrid_search',
    opening: {
      question: '一个技术问答助手经常漏掉带错误码的文档。你会如何设计召回和排序流程？',
      criteria: [criterion('用精确词召回覆盖错误码', '关键词', '全文', 'bm25', 'fts', '词法'), criterion('用向量召回补足语义匹配', '向量', '语义', 'embedding'), criterion('融合或重排候选文档', '融合', 'rrf', '重排', 'rerank')],
    },
    stretch: {
      question: '加入重排后，线上请求的尾延迟上升。你会如何定位耗时，并验证缩小候选集的影响？',
      criteria: [criterion('分段观测耗时', '耗时', '打点', '链路', '追踪', 'trace'), criterion('调整候选数量', 'top', '候选', '截断'), criterion('同时验证质量与延迟', '召回率', '命中率', 'ndcg', 'mrr')],
    },
    clarify: {
      question: '用户输入精确错误码时，关键词检索和向量检索分别能找到什么？两份结果怎样合并？',
      criteria: [criterion('精确匹配标识符', '精确', '词法', '倒排', '匹配错误码'), criterion('召回相近含义', '相似', '语义', '近义'), criterion('去重或按排名融合', '去重', 'rrf', '排名', '融合')],
    },
  },
  graph: {
    title: '状态图与断点恢复', node: 'llm_agent.orchestration.langgraph',
    opening: {
      question: '学习规划需要等待用户审核，有时会跨天。工作流如何记住进度，并在用户确认后继续执行？',
      criteria: [criterion('把执行状态持久化', '持久化', 'checkpoint', '检查点', '数据库'), criterion('通过稳定标识恢复会话', 'thread', '线程', '会话', '标识'), criterion('显式挂起与恢复', 'interrupt', 'resume', '挂起', '恢复执行')],
    },
    stretch: {
      question: '两个浏览器标签同时确认同一版草稿。你会怎样处理并发提交，并向用户反馈结果？',
      criteria: [criterion('校验状态或版本', '版本', '乐观锁', '状态校验'), criterion('原子更新或幂等处理', '原子', '事务', '幂等'), criterion('处理过期请求', '重载', '刷新', '409', '冲突')],
    },
    clarify: {
      question: '如果服务在等待审批时重启，需要从哪里读回哪些信息，才能接着上次的工作？',
      criteria: [criterion('恢复持久化状态', 'checkpoint', '检查点', '持久化', '数据库'), criterion('定位用户对应的会话', 'thread', '会话', '标识'), criterion('恢复正确的节点', '节点', '状态', '进度')],
    },
  },
  index: {
    title: '索引与查询计划', node: 'database.index.btree',
    opening: {
      question: '一张订单表经常按用户筛选并按创建时间排序。你会如何设计索引，并确认查询用了它？',
      criteria: [criterion('选择用户与时间的联合索引', '联合', '复合', '组合'), criterion('按过滤和排序设计列顺序', '最左', '顺序', '用户在前', 'user_id,'), criterion('检查查询计划', '执行计划', 'explain', '查询计划')],
    },
    stretch: {
      question: '这个索引读起来更快，但写入开始变慢。你会怎样解释代价，并决定是否保留？',
      criteria: [criterion('说明索引维护的写入成本', '维护', '写放大', '页分裂'), criterion('比较实际读写负载', '比例', '负载', '频率', '读写'), criterion('依据测量做取舍', '压测', '指标', '基准', '延迟')],
    },
    clarify: {
      question: '联合索引的列顺序为什么会影响排序？你会在 EXPLAIN 中检查哪些信息？',
      criteria: [criterion('说明前导列与顺序', '最左', '前导', '有序', '顺序'), criterion('检查实际使用的索引', 'key', '索引名', '索引扫描'), criterion('检查额外排序', 'filesort', '排序', 'sort')],
    },
  },
  tcp: {
    title: 'TCP 连接建立', node: 'network.tcp.handshake_wave',
    opening: {
      question: '客户端与服务器建立 TCP 连接时需要三次握手。请说明双方分别确认了什么。',
      criteria: [criterion('发起连接并同步初始序号', 'syn', '初始序', 'isn'), criterion('确认对端的初始序号', 'ack', '确认号'), criterion('验证双向收发能力', '双向', '收发', '发送和接收')],
    },
    stretch: {
      question: '第三次握手丢失后，客户端和服务器可能处于哪些状态？连接如何继续建立？',
      criteria: [criterion('区分两端连接状态', 'syn_rcvd', 'syn-received', 'syn_recv', '半连接'), criterion('服务器超时重传', '重传', '超时'), criterion('客户端再次确认', 'ack', '再次确认')],
    },
    clarify: {
      question: '假设连接只交换两个报文，服务器还无法确认哪一件事？请结合历史连接请求说明。',
      criteria: [criterion('识别历史或重复报文', '历史', '过期', '重复'), criterion('客户端确认对端序号', 'ack', '确认', '序列号'), criterion('说明资源消耗', '资源', '无效连接', '分配')],
    },
  },
  io: {
    title: 'I/O 多路复用', node: 'os.io.epoll_multiplexing',
    opening: {
      question: '面对大量连接和少量活跃请求，事件循环为什么适合使用 epoll？',
      criteria: [criterion('注册对描述符的关注', '注册', 'epoll_ctl', '监听'), criterion('从就绪队列获取事件', '就绪', 'epoll_wait'), criterion('减少反复遍历连接', '遍历', '扫描', '轮询')],
    },
    stretch: {
      question: '改用边缘触发后，服务偶尔停止读取某个连接。你会如何排查读取循环？',
      criteria: [criterion('采用非阻塞读取', '非阻塞', 'o_nonblock'), criterion('持续读取至暂时无数据', 'eagain', 'ewouldblock', '读空'), criterion('解释边缘触发条件', '变化', '边沿', '状态切换', '状态改变')],
    },
    clarify: {
      question: '同一个连接一直可读时，水平触发与边缘触发分别会在什么时候通知应用？',
      criteria: [criterion('说明水平触发重复通知', '持续', '重复', '一直'), criterion('说明边缘触发关注状态变化', '变化', '切换', '边沿'), criterion('解释需及时读完', '读完', '读空', 'eagain')],
    },
  },
}

export const tracks = [
  { id: 'agent', title: 'Agent 应用开发', topics: ['retrieval', 'graph', 'index'] },
  { id: 'backend', title: '后端工程开发', topics: ['index', 'tcp', 'io'] },
  { id: 'cs', title: '计算机基础', topics: ['tcp', 'io', 'index'] },
]

export function interviewOutline(track: typeof tracks[number], rounds: number) {
  return track.topics.slice(0, rounds / 2).map(key => topics[key].title)
}

export type Interview = {
  id: string; track: string; rounds: number; created: number; updated: number
  answers: string[]; draft: string; reviewed: string[]
}

export function trackFor(session: Interview) {
  return tracks.find(t => t.id === session.track) || tracks[0]
}

function matches(answer: string, c: Criterion) {
  const text = answer.toLowerCase()
  return c.terms.some(term => text.includes(term))
}

export function roundFor(session: Interview, index: number) {
  const topic = topics[trackFor(session).topics[Math.floor(index / 2)]]
  const followUp = index % 2 === 1
  const stretch = followUp && topic.opening.criteria.filter(c => matches(session.answers[index - 1] || '', c)).length >= 2
  const prompt = followUp ? (stretch ? topic.stretch : topic.clarify) : topic.opening
  return { ...prompt, title: topic.title, node: topic.node, kind: followUp ? '延伸追问' : '主题提问' }
}

export function evaluateRound(session: Interview, index: number) {
  const round = roundFor(session, index)
  const answer = session.answers[index]
  const hit = round.criteria.filter(c => matches(answer, c)).map(c => c.label)
  const missing = round.criteria.filter(c => !matches(answer, c)).map(c => c.label)
  return { ...round, hit, missing, answer }
}
