from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["开发调试台 (Playground)"])

PLAYGROUND_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>CS-Mentor · Phase 1 开发者流式调试台</title>
<style>
  :root {
    --bg: #0f172a;
    --panel: #1e293b;
    --panel-2: #0b1220;
    --border: #334155;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --primary: #3b82f6;
    --primary-hover: #2563eb;
    --ok: #10b981;
    --warn: #f59e0b;
    --tag-vec: #6366f1;
    --tag-fts: #0d9488;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.55;
    padding: 18px 22px;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 18px;
    margin-bottom: 16px;
  }
  .brand h1 { font-size: 18px; font-weight: 700; }
  .brand p { font-size: 12.5px; color: var(--muted); }
  .status-bar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .pill {
    font-size: 12px;
    padding: 4px 10px;
    border-radius: 999px;
    background: var(--panel-2);
    border: 1px solid var(--border);
    color: var(--muted);
  }
  .pill.ok { border-color: rgba(16,185,129,0.45); color: #6ee7b7; }
  .pill.warn { border-color: rgba(245,158,11,0.45); color: #fcd34d; }

  .layout {
    display: grid;
    grid-template-columns: 360px 1fr;
    gap: 16px;
  }
  @media (max-width: 980px) { .layout { grid-template-columns: 1fr; } }

  .card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px;
    margin-bottom: 16px;
  }
  .card h2 {
    font-size: 14.5px;
    font-weight: 700;
    margin-bottom: 12px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; margin-top: 8px; }
  input, select, textarea {
    width: 100%;
    background: var(--panel-2);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 8px 10px;
    border-radius: 8px;
    font-size: 13px;
  }
  textarea { resize: vertical; min-height: 76px; font-family: inherit; }
  .btn-row { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
  button {
    background: var(--primary);
    color: #fff;
    border: none;
    padding: 8px 14px;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s;
  }
  button:hover { background: var(--primary-hover); }
  button.secondary { background: #334155; }
  button.secondary:hover { background: #475569; }
  button.success { background: #059669; }
  button.success:hover { background: #047857; }

  .preset-list { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }
  .preset-btn {
    background: var(--panel-2);
    border: 1px solid var(--border);
    color: #cbd5e1;
    font-size: 12px;
    padding: 5px 10px;
    font-weight: 500;
  }
  .preset-btn:hover { border-color: var(--primary); color: #fff; background: #172554; }

  .debug-box {
    background: var(--panel-2);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px;
    margin-top: 12px;
    font-size: 12.5px;
  }
  .chunk-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(270px, 1fr)); gap: 10px; margin-top: 10px; }
  .chunk-card {
    background: #111827;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 11px;
    font-size: 12px;
  }
  .chunk-head { font-weight: 700; color: #93c5fd; margin-bottom: 4px; font-size: 12.5px; }
  .chunk-scores { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 6px; }
  .tag { font-size: 11px; padding: 1px 6px; border-radius: 4px; background: #1e293b; color: #cbd5e1; }
  .tag.vec { background: rgba(99,102,241,0.25); color: #c7d2fe; }
  .tag.fts { background: rgba(13,148,136,0.25); color: #99f6e4; }
  .chunk-body { color: #cbd5e1; max-height: 120px; overflow-y: auto; white-space: pre-wrap; }

  .answer-stream {
    background: var(--panel-2);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 16px;
    min-height: 180px;
    white-space: pre-wrap;
    font-size: 14px;
    line-height: 1.7;
    margin-top: 12px;
  }
  .tree-list { max-height: 240px; overflow-y: auto; font-size: 12.5px; }
  .tree-node { padding: 5px 0; border-bottom: 1px dashed rgba(51,65,85,0.6); }
  .small-msg { font-size: 12px; color: #6ee7b7; margin-top: 6px; }
  a.doc-link { color: #60a5fa; text-decoration: none; font-size: 12.5px; }
  a.doc-link:hover { text-decoration: underline; }
</style>
</head>
<body>
  <header>
    <div class="brand">
      <h1>CS-Mentor · Phase 1 开发者流式调试台</h1>
      <p>实时验证 JWT 认证、长期学习画像、CS 知识树、RRF 混合检索重排与 SSE 流式答疑 · <a class="doc-link" href="/docs" target="_blank">打开 Swagger /docs ↗</a></p>
    </div>
    <div class="status-bar" id="healthBar">
      <span class="pill">正在检查系统连接...</span>
    </div>
  </header>

  <div class="layout">
    <div>
      <div class="card">
        <h2>1. 知识库一键初始化</h2>
        <p style="font-size:12.5px;color:var(--muted);">首次启动点击下方按钮，自动写入 5 大学科知识点拓扑树与 4 篇精选计算机核心文档（自动层级切片 + 向量化 + 全文索引）。</p>
        <div class="btn-row">
          <button class="success" onclick="seedKB()">一键导入 CS 种子知识库</button>
          <button class="secondary" onclick="loadTree()">刷新知识树</button>
        </div>
        <div id="seedMsg" class="small-msg"></div>
      </div>

      <div class="card">
        <h2>2. 用户认证 & 学习画像 <span id="authBadge" class="pill">未登录</span></h2>
        <label>用户名 / 邮箱</label>
        <input id="authUser" value="cs_student" />
        <label>邮箱（注册用）</label>
        <input id="authEmail" value="student@csmentor.dev" />
        <label>密码</label>
        <input id="authPass" type="password" value="mentor123456" />
        <div class="btn-row">
          <button onclick="registerOrLogin('register')">快速注册</button>
          <button class="secondary" onclick="registerOrLogin('login')">登录</button>
        </div>
        <div id="profileArea" style="display:none;margin-top:10px;border-top:1px solid var(--border);padding-top:8px;">
          <label>目标求职岗位 (LearnerProfile)</label>
          <input id="targetRole" value="Agent / 大模型应用开发工程师" />
          <label>历史薄弱点摘要 (注入 Tutor 个性化讲解)</label>
          <input id="weaknessSummary" placeholder="例如：对 MVCC 幻读边界与 epoll ET 模式理解模糊" />
          <div class="btn-row">
            <button class="secondary" onclick="saveProfile()">保存学习画像</button>
          </div>
        </div>
        <div id="authMsg" class="small-msg"></div>
      </div>

      <div class="card">
        <h2>3. CS 知识拓扑树 (<span id="nodeCount">0</span>)</h2>
        <div id="treeBox" class="tree-list">点击上方「一键导入 CS 种子知识库」后展示...</div>
      </div>
    </div>

    <div>
      <div class="card">
        <h2>4. Agentic RAG 混合检索透视 & Tutor SSE 流式答疑</h2>
        <div class="preset-list">
          <button class="preset-btn" onclick="setQ('InnoDB 在可重复读级别下是如何解决幻读的？真的一点幻读都没有吗？', 'database')">测试题 1：MySQL MVCC 与幻读边界</button>
          <button class="preset-btn" onclick="setQ('epoll 为什么比 select 快？LT 和 ET 模式有什么本质区别？', 'os')">测试题 2：Linux epoll 红黑树与 ET/LT</button>
          <button class="preset-btn" onclick="setQ('为什么需要 RRF 混合检索？LangGraph Checkpointer 和 interrupt 解决什么问题？', 'llm_agent')">测试题 3：Agentic RAG & LangGraph</button>
          <button class="preset-btn" onclick="setQ('TCP 四次挥手为什么 TIME_WAIT 要等 2MSL？服务器大量 CLOSE_WAIT 怎么排查？', 'network')">测试题 4：TCP TIME_WAIT 与 CLOSE_WAIT</button>
        </div>

        <div style="display:grid;grid-template-columns:180px 1fr;gap:10px;">
          <div>
            <label>学科过滤 (可选)</label>
            <select id="askSubject">
              <option value="">全部学科 (全局检索)</option>
              <option value="llm_agent">llm_agent (大模型与Agent)</option>
              <option value="database">database (数据库系统)</option>
              <option value="os">os (操作系统)</option>
              <option value="network">network (计算机网络)</option>
              <option value="dsa">dsa (数据结构与算法)</option>
            </select>
          </div>
          <div>
            <label>向 CS-Mentor 提问</label>
            <input id="askInput" value="InnoDB 在可重复读级别下是如何解决幻读的？真的一点幻读都没有吗？" />
          </div>
        </div>

        <div class="btn-row">
          <button onclick="askStream()">发送提问 (SSE 流式回答 + 检索透视)</button>
          <button class="secondary" onclick="onlyRetrieve()">仅运行 RAG 混合检索调试</button>
        </div>

        <div class="debug-box" id="ragDebugBox">
          <div style="color:var(--muted);">RAG 检索诊断区：发送提问后，这里将实时显示 Query 改写、双路召回分数 (Vector + FTS)、RRF 融合与 Rerank 重排结果。</div>
        </div>

        <div class="answer-stream" id="answerBox">等待提问...</div>
      </div>
    </div>
  </div>

<script>
  let token = localStorage.getItem('cs_mentor_token') || '';

  function authHeaders() {
    const h = { 'Content-Type': 'application/json' };
    if (token) h['Authorization'] = 'Bearer ' + token;
    return h;
  }

  async function refreshHealth() {
    try {
      const r = await fetch('/api/v1/system/health');
      const d = await r.json();
      const bar = document.getElementById('healthBar');
      bar.innerHTML = `
        <span class="pill ${d.postgres_connected ? 'ok' : 'warn'}">PG+pgvector: ${d.postgres_connected && d.pgvector_ok !== false ? '已就绪' : '未连接'}</span>
        <span class="pill ${d.redis_connected ? 'ok' : 'warn'}">Redis: ${d.redis_connected ? '已连接' : '未启动(可选)'}</span>
        <span class="pill">${d.llm_mode}</span>
        <span class="pill">知识节点: ${d.stats.knowledge_nodes} | 切片: ${d.stats.kb_chunks}</span>
      `;
    } catch (e) {}
  }

  async function seedKB() {
    const msg = document.getElementById('seedMsg');
    msg.textContent = '正在切片并计算向量入库，请稍候...';
    const r = await fetch('/api/v1/knowledge/seed', { method: 'POST' });
    const d = await r.json();
    if (r.ok) {
      msg.textContent = `导入完成！新增节点 ${d.nodes_created} 个，依赖边 ${d.edges_created} 条，当前总切片 ${d.total_chunks} 条 (${d.embedding_mode})`;
      await refreshHealth();
      await loadTree();
    } else {
      msg.textContent = '导入失败: ' + JSON.stringify(d);
    }
  }

  async function loadTree() {
    const r = await fetch('/api/v1/knowledge/tree');
    if (!r.ok) return;
    const d = await r.json();
    document.getElementById('nodeCount').textContent = d.total_nodes;
    const box = document.getElementById('treeBox');
    if (!d.tree.length) {
      box.textContent = '暂无知识点，请点击上方一键导入。';
      return;
    }
    const lines = [];
    function walk(nodes, depth) {
      for (const n of nodes) {
        const pad = '　'.repeat(depth);
        const pre = n.prerequisites.length ? ` <span style="color:#f59e0b">[前置: ${n.prerequisites.join(', ')}]</span>` : '';
        lines.push(`<div class="tree-node">${pad}<b>[${n.subject}] ${n.name}</b> <span style="color:#94a3b8">(难度${n.difficulty})</span>${pre}</div>`);
        if (n.children && n.children.length) walk(n.children, depth + 1);
      }
    }
    walk(d.tree, 0);
    box.innerHTML = lines.join('');
  }

  async function registerOrLogin(mode) {
    const msg = document.getElementById('authMsg');
    const username = document.getElementById('authUser').value.trim();
    const email = document.getElementById('authEmail').value.trim();
    const password = document.getElementById('authPass').value;
    const url = mode === 'register' ? '/api/v1/auth/register' : '/api/v1/auth/login';
    const body = mode === 'register'
      ? { email, username, password, target_role: 'Agent / 大模型应用开发工程师' }
      : { account: username, password };

    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const d = await r.json();
    if (r.ok) {
      token = d.access_token;
      localStorage.setItem('cs_mentor_token', token);
      msg.textContent = `已登录为 ${d.user.username}`;
      await loadProfile();
    } else {
      msg.textContent = d.detail || JSON.stringify(d);
    }
  }

  async function loadProfile() {
    if (!token) return;
    const r = await fetch('/api/v1/profile', { headers: authHeaders() });
    if (!r.ok) return;
    const d = await r.json();
    document.getElementById('authBadge').textContent = d.user.username;
    document.getElementById('authBadge').className = 'pill ok';
    document.getElementById('profileArea').style.display = 'block';
    document.getElementById('targetRole').value = d.profile.target_role || '';
    document.getElementById('weaknessSummary').value = d.profile.weakness_summary || '';
  }

  async function saveProfile() {
    const r = await fetch('/api/v1/profile', {
      method: 'PATCH',
      headers: authHeaders(),
      body: JSON.stringify({
        target_role: document.getElementById('targetRole').value,
        weakness_summary: document.getElementById('weaknessSummary').value || null
      })
    });
    if (r.ok) document.getElementById('authMsg').textContent = '学习画像已更新！下次提问将自动注入个性化上下文。';
  }

  function setQ(q, subj) {
    document.getElementById('askInput').value = q;
    document.getElementById('askSubject').value = subj || '';
  }

  function renderRetrieval(data) {
    const dbg = data.debug;
    const box = document.getElementById('ragDebugBox');
    const cards = (data.items || []).map((c, idx) => `
      <div class="chunk-card">
        <div class="chunk-head">#${idx + 1} ${c.heading_path}</div>
        <div class="chunk-scores">
          ${c.recall_sources.map(s => `<span class="tag ${s === 'vector' ? 'vec' : 'fts'}">${s.toUpperCase()}</span>`).join('')}
          <span class="tag">Rerank: ${c.rerank_score}</span>
          <span class="tag">Vec: ${c.vector_score}</span>
          <span class="tag">FTS: ${c.fts_score}</span>
        </div>
        <div class="chunk-body">${c.content.replace(/</g, '&lt;')}</div>
      </div>
    `).join('');

    box.innerHTML = `
      <div><b>改写后查询 (${dbg.rewrite_mode})：</b>${dbg.rewritten_query}</div>
      <div style="margin-top:4px;color:var(--muted);">
        提取关键词: <b>${(dbg.extracted_keywords || []).join(', ') || '无'}</b> ·
        向量候选: ${dbg.vector_candidates} · 全文候选: ${dbg.fts_candidates} ·
        重排器: ${dbg.rerank_mode} · 证据充分: <b>${dbg.evidence_sufficient ? '是' : '否'}</b> ·
        检索耗时: <b>${dbg.latency_ms} ms</b>
      </div>
      <div class="chunk-grid">${cards || '<div style="color:#fcd34d">未召回到匹配切片，请先点击左侧「一键导入 CS 种子知识库」！</div>'}</div>
    `;
  }

  async function onlyRetrieve() {
    const query = document.getElementById('askInput').value.trim();
    const subject = document.getElementById('askSubject').value || null;
    const r = await fetch('/api/v1/knowledge/retrieve', {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify({ query, subject, top_k: 4 })
    });
    const d = await r.json();
    if (r.ok) renderRetrieval(d);
  }

  async function askStream() {
    const question = document.getElementById('askInput').value.trim();
    const subject = document.getElementById('askSubject').value || null;
    const ansBox = document.getElementById('answerBox');
    ansBox.textContent = '正在执行混合检索与流式生成...';

    const resp = await fetch('/api/v1/learning/ask', {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify({ question, subject, top_k: 4 })
    });

    if (!resp.ok) {
      ansBox.textContent = '请求失败: ' + (await resp.text());
      return;
    }

    ansBox.textContent = '';
    const reader = resp.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let currentEvent = 'message';

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (line.startsWith('event: ')) {
          currentEvent = line.slice(7).trim();
        } else if (line.startsWith('data: ')) {
          const payload = JSON.parse(line.slice(6));
          if (currentEvent === 'retrieval') {
            renderRetrieval(payload);
          } else if (currentEvent === 'token') {
            ansBox.textContent += payload.content;
          }
        }
      }
    }
  }

  refreshHealth();
  loadTree();
  loadProfile();
</script>
</body>
</html>
"""


@router.get("/playground", response_class=HTMLResponse, include_in_schema=False)
async def developer_playground() -> HTMLResponse:
    return HTMLResponse(content=PLAYGROUND_HTML)
